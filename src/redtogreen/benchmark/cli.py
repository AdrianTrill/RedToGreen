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
from redtogreen.benchmark.ci_cases import (
    download,
    load_answers,
    load_cases,
    with_todays_logs,
)
from redtogreen.benchmark.ci_run import CiBenchmark
from redtogreen.benchmark.dated_index import SandboxesWithDatedIndex
from redtogreen.benchmark.forks import Forks
from redtogreen.benchmark.issue_run import DATASET as TASKS
from redtogreen.benchmark.issue_run import IssueBenchmark
from redtogreen.benchmark.judge import Judge
from redtogreen.benchmark.report import load_results, write_tables
from redtogreen.benchmark.select import Selection
from redtogreen.flow.budget import Prices
from redtogreen.flow.model import connect, missing_small_model
from redtogreen.flow.services import Services
from redtogreen.github.app import TIMEOUT
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)
ci = typer.Typer(no_args_is_help=True, help="Benchmark 1: failed CI runs from CI-REPAIR-BENCH.")
issues = typer.Typer(no_args_is_help=True, help="Benchmark 2: issues from SWE-rebench.")
app.add_typer(ci, name="ci")
app.add_typer(issues, name="issues")

DATA = Path(".benchmark")
DATASET = DATA / "ci-repair-bench.parquet"
CI_RESULTS = Path("results/ci-repair-bench")
ISSUE_RESULTS = Path("results") / TASKS.split("/")[1]


class Split(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    SECOND_TEST = "second-test"
    THIRD_TEST = "third-test"


Organization = Annotated[str, typer.Option(help="GitHub organization that holds the forks.")]
Task = Annotated[str, typer.Option(help="Only this task. By default, all of them.")]


@app.callback()
def main() -> None:
    """Measure how often RedToGreen really fixes a problem."""
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("redtogreen.benchmark").setLevel(logging.INFO)


@ci.command("select")
def select_cases(organization: Organization = "redtogreen-bench") -> None:
    """Find failures that still fail today and whose original fix still passes."""
    download(DATASET)
    CI_RESULTS.mkdir(parents=True, exist_ok=True)
    selection = Selection(
        load_cases(DATASET), load_answers(DATASET), _judge(organization), CI_RESULTS, DATA
    )
    selection.run(CI_RESULTS / "cases.json")
    typer.echo(f"The cases are in {CI_RESULTS / 'cases.json'}")


@ci.command("run")
def run_cases(
    split: Annotated[Split, typer.Option(help="Which cases to work on.")],
    system: Annotated[System, typer.Option(help="Which system to test.")],
    organization: Organization = "redtogreen-bench",
    at_once: Annotated[int, typer.Option(help="How many cases to work on in parallel.")] = 3,
) -> None:
    """Let a system work on the chosen cases, and have the real CI check every patch."""
    download(DATASET)
    # Without any setting, RedToGreen uses the small model. So .env must not count for it.
    settings = Settings(_env_file=None) if system is System.SMALL_MODEL else Settings()
    if settings.uses_small_model and (missing := missing_small_model()):
        raise typer.BadParameter(missing)
    cases = load_cases(DATASET)
    services = Services(
        sandboxes=SandboxesWithDatedIndex(DockerSandboxes(docker.from_env())),
        model=connect(settings),
        prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
        caps=settings.caps,
        repos=DATA,
        small_model=settings.uses_small_model,
    )
    records = DATA / "records" / split
    benchmark = CiBenchmark(services, _judge(organization), CI_RESULTS / split, records)
    chosen = [with_todays_logs(cases[case], DATA / "logs") for case in _chosen(split)]
    benchmark.run(system, chosen, at_once)


@ci.command("report")
def report_cases(split: Annotated[Split, typer.Option(help="Which cases to report on.")]) -> None:
    """Write the tables, once every case has a result."""
    answers, cases = load_answers(DATASET), _chosen(split)
    groups = {
        "All cases": cases,
        "Only formatting or linting": [case for case in cases if answers[case].only_style],
        "Everything else": [case for case in cases if not answers[case].only_style],
    }
    text = write_tables(load_results(CI_RESULTS / split), groups)
    title = f"# CI-REPAIR-BENCH: {split.replace('-', ' ')} cases"
    (CI_RESULTS / split / "README.md").write_text(f"{title}\n\n{text}")
    typer.echo(text)


@issues.command("select")
def select_tasks(task: Task = "") -> None:
    """Find the Python tasks whose own fix passes on this machine."""
    ISSUE_RESULTS.mkdir(parents=True, exist_ok=True)
    benchmark = IssueBenchmark(DATA, ISSUE_RESULTS)
    benchmark.select([task] if task else benchmark.python_tasks())


@issues.command("run")
def run_tasks(
    system: Annotated[System, typer.Option(help="Which system to test.")], task: Task = ""
) -> None:
    """Let a system work on the usable tasks, and have the hidden tests check every patch."""
    benchmark = IssueBenchmark(DATA, ISSUE_RESULTS)
    benchmark.run(system, [name for name in benchmark.usable if task in ("", name)])


@issues.command("report")
def report_tasks() -> None:
    """Write the tables, once every task has a result."""
    tasks = IssueBenchmark(DATA, ISSUE_RESULTS).usable
    text = write_tables(load_results(ISSUE_RESULTS), {"All tasks": tasks})
    (ISSUE_RESULTS / "README.md").write_text(f"# SWE-rebench, July 2026\n\n{text}")
    typer.echo(text)


def _chosen(split: Split) -> list[str]:
    chosen: list[str] = json.loads((CI_RESULTS / "cases.json").read_text())[split]
    return chosen


def _judge(organization: str) -> Judge:
    """Use the GitHub login of the `gh` command, so that no token has to be stored."""
    token = subprocess.run(
        ["gh", "auth", "token"], check=True, capture_output=True, text=True
    ).stdout.strip()
    return Judge(Forks(GitHub(token, timeout=TIMEOUT), organization), DATA / "judge")
