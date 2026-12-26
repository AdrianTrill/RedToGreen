"""The `redtogreen` command."""

import tempfile
from pathlib import Path
from typing import Annotated

import docker
import typer

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import Services, build_graph
from redtogreen.flow.model import connect
from redtogreen.flow.report import write_report
from redtogreen.flow.reproduce import reproduce as reproduce_step
from redtogreen.flow.state import Failure, Outcome, State
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback()
def main() -> None:
    """Turn failing CI runs into tested draft pull requests."""


@app.command()
def reproduce(
    repo: Annotated[str, typer.Argument(help="URL or path of a git repository.")],
    revision: Annotated[str, typer.Argument(help="Branch or commit that failed.")],
    job: Annotated[str, typer.Option(help="ID of the failed job in the workflow file.")],
    step: Annotated[str, typer.Option(help="Name of the failed step, as GitHub shows it.")],
    workflow: Annotated[str, typer.Option(help="Workflow file.")] = ".github/workflows/ci.yml",
) -> None:
    """Repeat a failed CI step in the sandbox and show how it behaves."""
    source = str(Path(repo).resolve()) if Path(repo).exists() else repo
    with tempfile.TemporaryDirectory() as folder:
        checkout = GitRepo.fetch(Path(folder) / "repo.git", source, revision)
        parsed = parse_workflow(checkout.read(workflow))
        result = reproduce_step(docker.from_env(), checkout.archive(), parsed, job, step)
    typer.echo(result.example.result.output)
    failures = sum(not attempt.result.passed for attempt in result.attempts)
    typer.echo(f"{step}: {result.behavior} ({failures} of {len(result.attempts)} runs failed)")


@app.command()
def fix(
    repo: Annotated[str, typer.Argument(help="URL or path of a git repository.")],
    revision: Annotated[str, typer.Argument(help="Branch or commit that failed.")],
    job: Annotated[str, typer.Option(help="ID of the failed job in the workflow file.")],
    step: Annotated[str, typer.Option(help="Name of the failed step, as GitHub shows it.")],
    workflow: Annotated[str, typer.Option(help="Workflow file.")] = ".github/workflows/ci.yml",
    log: Annotated[Path | None, typer.Option(help="File with the log of the failed step.")] = None,
) -> None:
    """Look for a fix, and print the report and the patch. Nothing is sent to GitHub."""
    settings = Settings()
    source = str(Path(repo).resolve()) if Path(repo).exists() else repo
    with tempfile.TemporaryDirectory() as folder:
        commit = GitRepo.fetch(Path(folder) / "find.git", source, revision).commit
        services = Services(
            docker=docker.from_env(),
            model=connect(settings),
            prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
            caps=settings.caps,
            repos=Path(folder),
        )
        failure = Failure(
            source=source,
            commit=commit,
            workflow=workflow,
            job=job,
            step=step,
            log=log.read_text() if log else "",
        )
        result = build_graph().invoke(State(failure=failure), context=services)
    state = State.model_validate(result)
    typer.echo(write_report(state))
    if state.outcome is Outcome.FIXED and state.verification:
        typer.echo(f"\n{state.verification.verdict.patch}")
