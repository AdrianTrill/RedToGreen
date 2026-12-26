"""The `redtogreen` command."""

import tempfile
from pathlib import Path
from typing import Annotated

import docker
import typer

from redtogreen.flow.reproduce import reproduce as reproduce_step
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import open_sandbox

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
        python = parsed.jobs[job].python
        with open_sandbox(docker.from_env(), checkout.archive(), python=python) as sandbox:
            result = reproduce_step(sandbox, parsed, job, step)
    failure = next((attempt for attempt in result.attempts if not attempt.passed), None)
    if failure:
        typer.echo(failure.output)
    failures = sum(not attempt.passed for attempt in result.attempts)
    typer.echo(f"{step}: {result.behavior} ({failures} of {len(result.attempts)} runs failed)")
