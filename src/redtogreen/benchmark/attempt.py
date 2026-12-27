"""What a system did with a case, and how it went."""

from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.judge import Conclusion
from redtogreen.checks.models import Rejection
from redtogreen.flow.budget import Spent
from redtogreen.flow.intake import find_problems
from redtogreen.flow.state import Problem
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo


class System(StrEnum):
    REDTOGREEN = "redtogreen"
    ONE_PROMPT = "one-prompt"
    FORMATTERS = "formatters"


class Try(BaseModel):
    """One patch, and what the project's real CI said about it."""

    patch: str
    passes_sandbox: bool
    broken_rules: list[Rejection] = []
    pushed: str = ""
    conclusion: Conclusion = Conclusion.FAILED
    """A case stays unfixed if there is no patch, so that is the default."""


class Attempt(BaseModel):
    case: str
    system: System
    outcome: str
    """How the system itself describes the result."""
    tries: list[Try] = []
    spent: Spent = Spent()
    downloaded_itself: bool = False
    """The project was installed from PyPI, where a later version may contain the fix."""

    @property
    def fixed_at_once(self) -> bool:
        return bool(self.tries) and _is_fixed(self.tries[0])

    @property
    def fixed(self) -> bool:
        return any(_is_fixed(attempt) for attempt in self.tries)

    @property
    def wrong_fix(self) -> bool:
        """The first patch passed in the sandbox but failed the real check."""
        return bool(self.tries) and self.tries[0].passes_sandbox and not self.fixed_at_once


class Solution(BaseModel):
    """What an agent tells Harbor. Whether it is right is decided later, by hidden tests."""

    outcome: str
    patch: str = ""
    broken_rules: list[Rejection] = []
    spent: Spent
    downloaded_itself: bool = False


def _is_fixed(attempt: Try) -> bool:
    return attempt.conclusion is Conclusion.PASSED and not attempt.broken_rules


def prepare(case: Case, folder: Path) -> tuple[GitRepo, list[Problem]]:
    """Set up what a system may see: one commit without history, the workflow and the logs."""
    repo = GitRepo.fetch(folder / f"{case.commit}.git", case.url, case.commit)
    workflow_file = {case.workflow_path: case.workflow.encode()}
    repo.start_from(repo.replace(repo.original_tree, workflow_file))
    return repo, find_problems(parse_workflow(case.workflow, repo.find), case.logs)
