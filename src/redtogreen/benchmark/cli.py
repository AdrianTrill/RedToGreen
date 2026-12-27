"""The `redtogreen-benchmark` command."""

import json
import logging
import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import docker
import typer
from githubkit import GitHub

from redtogreen.benchmark.attempt import System
from redtogreen.benchmark.ci_cases import download, load_answers, load_cases
from redtogreen.benchmark.ci_run import CiBenchmark
from redtogreen.benchmark.forks import Forks
from redtogreen.benchmark.judge import Judge
from redtogreen.benchmark.report import load_results, write_tables
from redtogreen.benchmark.select import DEVELOPMENT, SEED, Selection
from redtogreen.flow.budget import Prices
from redtogreen.flow.model import connect
from redtogreen.flow.nodes import Services
from redtogreen.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)

DATA = Path(".benchmark")
DATASET = DATA / "ci-repair-bench.parquet"
RESULTS = Path("results/ci-repair-bench")


class Split(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"


Organization = Annotated[str, typer.Option(help="GitHub organization that holds the forks.")]


@app.callback()
def main() -> None:
    """Measure how often RedToGreen really fixes a problem."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("redtogreen").setLevel(logging.INFO)


@app.command()
def select(organization: Organization = "redtogreen-bench") -> None:
    """Find failures that still fail today and whose original fix still passes."""
    download(DATASET)
    RESULTS.mkdir(parents=True, exist_ok=True)
    selection = Selection(
        load_cases(DATASET), load_answers(DATASET), _judge(organization), RESULTS, DATA
    )
    usable = selection.run()
    chosen = {
        "seed": SEED,
        "development": usable[:DEVELOPMENT],
        "test": usable[DEVELOPMENT:],
    }
    (RESULTS / "cases.json").write_text(json.dumps(chosen, indent=2) + "\n")
    typer.echo(f"{len(usable)} cases are in {RESULTS / 'cases.json'}")


@app.command()
def run(
    split: Annotated[Split, typer.Option(help="Which cases to work on.")],
    system: Annotated[System, typer.Option(help="Which system to test.")],
    organization: Organization = "redtogreen-bench",
    at_once: Annotated[int, typer.Option(help="How many cases to work on in parallel.")] = 3,
) -> None:
    """Let a system work on the chosen cases, and have the real CI check every patch."""
    download(DATASET)
    cases, settings = load_cases(DATASET), Settings()
    services = Services(
        docker=docker.from_env(),
        model=connect(settings),
        prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
        caps=settings.caps,
        repos=DATA,
    )
    benchmark = CiBenchmark(services, _judge(organization), RESULTS / split)
    benchmark.run(system, [cases[case] for case in _chosen(split)], at_once)


@app.command()
def report(split: Annotated[Split, typer.Option(help="Which cases to report on.")]) -> None:
    """Write the tables for the cases that all systems have finished."""
    answers, results = load_answers(DATASET), load_results(RESULTS / split)
    finished = [case for case in _chosen(split) if all(case in done for done in results.values())]
    groups = {
        "All cases": finished,
        "Only formatting or linting": [case for case in finished if answers[case].only_style],
        "Everything else": [case for case in finished if not answers[case].only_style],
    }
    text = write_tables(results, groups)
    (RESULTS / split / "README.md").write_text(f"# CI-REPAIR-BENCH: {split} cases\n\n{text}")
    typer.echo(text)


def _chosen(split: Split) -> list[str]:
    chosen: list[str] = json.loads((RESULTS / "cases.json").read_text())[split]
    return chosen


def _judge(organization: str) -> Judge:
    """Use the GitHub login of the `gh` command, so that no token has to be stored."""
    token = subprocess.run(
        ["gh", "auth", "token"], check=True, capture_output=True, text=True
    ).stdout.strip()
    return Judge(Forks(GitHub(token), organization), DATA / "judge")
