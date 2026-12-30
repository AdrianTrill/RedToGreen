"""The `redtogreen` command."""

import logging
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import docker
import typer
import uvicorn

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_graph
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.model import connect, missing_small_model
from redtogreen.flow.report import write_report
from redtogreen.flow.reproduce import reproduce as reproduce_step
from redtogreen.flow.services import Services
from redtogreen.flow.state import Outcome, Problem, State
from redtogreen.github.register import register
from redtogreen.github.server import create_server
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import ServerSettings, Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)

RepoArgument = Annotated[str, typer.Argument(help="URL or path of a git repository.")]
RevisionArgument = Annotated[str, typer.Argument(help="Branch or commit that failed.")]
JobOption = Annotated[str, typer.Option(help="ID of the failed job in the workflow file.")]
StepOption = Annotated[str, typer.Option(help="Name of the failed step, as GitHub shows it.")]
WorkflowOption = Annotated[str, typer.Option(help="Workflow file.")]
CI = ".github/workflows/ci.yml"


@app.callback()
def main() -> None:
    """Turn failing CI runs into tested draft pull requests."""


@app.command()
def reproduce(
    repo: RepoArgument,
    revision: RevisionArgument,
    job: JobOption,
    step: StepOption,
    workflow: WorkflowOption = CI,
) -> None:
    """Repeat a failed CI step in the sandbox and show how it behaves."""
    with _checkout(repo, revision) as (checkout, folder):
        problem = _find(checkout, workflow, job, step)
        sources = with_hooks(checkout, checkout.original_tree, folder / "hooks")
        result = reproduce_step(
            DockerSandboxes(docker.from_env()), sources, problem.job, problem.step
        )
    typer.echo(result.example.result.output)
    failures = sum(not attempt.result.passed for attempt in result.attempts)
    typer.echo(f"{step}: {result.behavior} ({failures} of {len(result.attempts)} runs failed)")


@app.command()
def fix(
    repo: RepoArgument,
    revision: RevisionArgument,
    job: JobOption,
    step: StepOption,
    workflow: WorkflowOption = CI,
) -> None:
    """Look for a fix, and print the report and the patch. Nothing is sent to GitHub."""
    settings = Settings()
    _require_model(settings)
    with _checkout(repo, revision) as (checkout, folder):
        services = Services(
            sandboxes=DockerSandboxes(docker.from_env()),
            model=connect(settings),
            prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
            caps=settings.caps,
            repos=folder,
            small_model=settings.uses_small_model,
        )
        start = State(commit=checkout.commit, problems=[_find(checkout, workflow, job, step)])
        state = State.model_validate(build_graph().invoke(start, context=services))
    typer.echo(write_report(state))
    if state.outcome is Outcome.FIXED and state.verification:
        typer.echo(f"\n{state.verification.verdict.patch}")


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Address to listen on.")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on.")] = 8000,
) -> None:
    """Run the GitHub App: receive webhooks and work on failed runs."""
    # Libraries log the address of every request, including that of a private model server.
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("redtogreen").setLevel(logging.INFO)
    settings = ServerSettings()
    _require_model(settings)
    typer.echo(f"Listening on http://{host}:{port}")
    uvicorn.run(create_server(settings), host=host, port=port, log_config=None)


@app.command()
def create_app(
    name: Annotated[str, typer.Argument(help="Name of the App. It must be unique on GitHub.")],
    webhook_url: Annotated[
        str, typer.Option(help="Where GitHub sends events, for example https://…/webhooks.")
    ] = "https://redtogreen.invalid/webhooks",
) -> None:
    """Register your own GitHub App. A page opens with everything filled in."""
    created = register(name, webhook_url)
    typer.echo(f"Created {created.name}. Its key is in {created.key_file}, and .env is updated.")
    typer.echo(f"Now choose the repositories it may work on: {created.install_url}")


def _require_model(settings: Settings) -> None:
    """Explain what is missing right away, and not in the middle of the first run."""
    missing = missing_small_model() if settings.uses_small_model else ""
    if missing:
        typer.echo(missing, err=True)
        raise typer.Exit(1)


@contextmanager
def _checkout(repo: str, revision: str) -> Iterator[tuple[GitRepo, Path]]:
    source = str(Path(repo).resolve()) if Path(repo).exists() else repo
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        commit = GitRepo.fetch(folder / "find.git", source, revision).commit
        yield GitRepo.open(folder / f"{commit}.git", source, commit), folder


def _find(checkout: GitRepo, workflow: str, job_id: str, label: str) -> Problem:
    for _, job in parse_workflow(checkout.read(workflow), checkout.find).all_runnable:
        for step in job.steps:
            if job.id == job_id and step.label == label:
                return Problem(job=job, step=step)
    raise typer.BadParameter(f"{workflow} has no step {label!r} in a job {job_id!r}")
