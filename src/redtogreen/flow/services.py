"""What the steps of a run work with, besides the state."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml
from langchain_core.language_models import BaseChatModel
from pydantic import ValidationError

from redtogreen.flow.budget import Meter, Prices
from redtogreen.flow.state import PullRequest, State
from redtogreen.github.workflow import (
    FOLDER,
    RunnableJob,
    RunnableStep,
    Workflow,
    parse_workflow,
    suite_steps,
)
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, Sandboxes
from redtogreen.settings import Caps


class Publisher(Protocol):
    """Brings results to GitHub."""

    def publish(self, state: State) -> PullRequest:
        """Open a draft pull request, or add another commit to the one that is open."""

    def comment(self, state: State) -> None:
        """Explain why there is no fix, or why there won't be another attempt."""


@dataclass(frozen=True)
class Services:
    sandboxes: Sandboxes
    model: BaseChatModel
    prices: Prices
    caps: Caps
    repos: Path
    publisher: Publisher | None = None
    ready_made: bool = False
    """Whether the sandboxes already have everything installed that the project needs."""
    small_model: bool = False
    """Whether the model is too small to work as an agent. Then it only answers short questions."""
    refuse: Callable[[str], str] | None = None
    """Names a reason if the agent must not run a command. The benchmarks hide solutions with it."""

    @property
    def cache(self) -> Path:
        """Holds pre-commit checks and packages, so that a run downloads them only once."""
        folder = self.repos / "cache"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def repo(self, state: State) -> GitRepo:
        """Return the project as the agent finds it. For an issue, it includes the new test."""
        repo = GitRepo(self.repos / f"{state.commit}.git")
        return repo.with_patch(state.test_patch) if state.test_patch else repo

    def find_suite_step(
        self, repo: GitRepo, failed: Sequence[RunnableJob] = ()
    ) -> tuple[RunnableJob, RunnableStep] | None:
        """Find the step that runs the full test suite in the project's workflows."""
        if self.ready_made:
            return _only_the_tests()
        return next(suite_steps(_workflows(repo), failed), None)


def limits_for(meter: Meter) -> Limits:
    """Keep every sandbox within the time that is left."""
    defaults = Limits()
    seconds = max(1, meter.seconds_left)
    return Limits(
        command_seconds=min(defaults.command_seconds, seconds),
        lifetime_seconds=int(min(defaults.lifetime_seconds, seconds + 60)),
    )


def _only_the_tests() -> tuple[RunnableJob, RunnableStep]:
    """Where everything is installed, the setup steps of a workflow would only get in the way."""
    step = RunnableStep(number=1, label="Run all tests", command="python -m pytest")
    job = RunnableJob(id="tests", name="tests", python="3.12", runner="ubuntu-latest", steps=[step])
    return job, step


def _workflows(repo: GitRepo) -> list[Workflow]:
    """Read every workflow of the project, skipping files that can't be understood."""
    workflows: list[Workflow] = []
    for path in repo.list_folder(FOLDER):
        if path.endswith((".yml", ".yaml")):
            try:
                workflows.append(parse_workflow(repo.read(path), repo.find))
            except (yaml.YAMLError, ValidationError, UnicodeDecodeError):
                continue
    return workflows
