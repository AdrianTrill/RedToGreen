"""What a system did with a case, and how it went."""

import logging
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.dated_index import with_index_ready
from redtogreen.benchmark.forks import CiPausedError
from redtogreen.benchmark.judge import Conclusion
from redtogreen.checks.models import Rejection
from redtogreen.flow.budget import Spent
from redtogreen.flow.intake import find_problems
from redtogreen.flow.state import Problem, Review
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo

log = logging.getLogger(__name__)

MAX_CRASHES = 3


class System(StrEnum):
    REDTOGREEN = "redtogreen"
    SMALL_MODEL = "redtogreen-small"
    """RedToGreen as it works without a key."""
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
    review: Review | None = None
    """What RedToGreen's reviewer thought of the patch, before the real check."""


class Attempt(BaseModel):
    case: str
    system: System
    outcome: str
    """How the system itself describes the result."""
    tries: list[Try] = []
    spent: Spent = Spent()
    downloaded_itself: bool = False
    """The project was installed from PyPI, where a later version may contain the fix."""
    crashes: int = 0
    """How often the system crashed on this case, if it never got to an end."""

    @property
    def fixed_at_once(self) -> bool:
        return bool(self.tries) and is_fixed(self.tries[0])

    @property
    def fixed(self) -> bool:
        return any(is_fixed(attempt) for attempt in self.tries)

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


def is_fixed(attempt: Try) -> bool:
    return attempt.conclusion is Conclusion.PASSED and not attempt.broken_rules


def is_open(file: Path) -> bool:
    """Tell whether a case has no result yet, or crashed and may be repeated."""
    return not file.exists() or 0 < _load(file).crashes < MAX_CRASHES


def save(file: Path, case: str, system: System, run: Callable[[], Attempt]) -> None:
    """Let a system work on a case and save the result.

    A crash may come from an outage, so the case can be repeated. But it never disappears: until
    then it counts as not fixed.
    """
    try:
        attempt = run()
    except CiPausedError as error:
        # Without the real check, there is no result. The case stays open.
        log.warning("%s has to wait with case %s: %s", system, case, error)
        return
    except Exception as error:
        log.exception("%s crashed on case %s", system, case)
        crashes = 1 + (_load(file).crashes if file.exists() else 0)
        outcome = f"crashed: {type(error).__name__}"
        attempt = Attempt(case=case, system=system, outcome=outcome, crashes=crashes)
    file.write_text(attempt.model_dump_json(indent=2) + "\n")
    log.info("%s, case %s: %s, fixed: %s", system, case, attempt.outcome, attempt.fixed)


def _load(file: Path) -> Attempt:
    return Attempt.model_validate_json(file.read_text())


def prepare(case: Case, folder: Path) -> tuple[GitRepo, list[Problem]]:
    """Set up what a system may see: one commit without history, the workflow and the logs."""
    repo = GitRepo.fetch(folder / f"{case.commit}.git", case.url, case.commit)
    repo.start_from(case.starting_point(repo))
    workflow = parse_workflow(with_index_ready(case.workflow), repo.find)
    return repo, find_problems(workflow, case.logs)
