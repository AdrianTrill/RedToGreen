"""What a run knows. LangGraph saves this after every step, so a run can continue later."""

from enum import StrEnum

from langchain_core.messages import AnyMessage
from pydantic import BaseModel

from redtogreen.checks.models import Verdict
from redtogreen.flow.budget import Spent
from redtogreen.flow.job import StepRun
from redtogreen.flow.reproduce import Reproduction


class Failure(BaseModel):
    """What failed. Besides the project's files, this is all the agent gets to know."""

    source: str
    """URL or path of the repository."""
    commit: str
    workflow: str
    job: str
    step: str
    log: str = ""


class Category(StrEnum):
    CODE_BUG = "code bug"
    LINT = "formatting or linting"
    DEPENDENCY = "dependency or config"
    FLAKY = "flaky test"
    INFRASTRUCTURE = "infrastructure"


class Diagnosis(BaseModel):
    category: Category
    cause: str
    same_failure: bool = True
    """Whether the sandbox shows the failure from CI, and not one of its own."""


class Proposal(BaseModel):
    """What the agent hands in. Nothing in it has been checked yet."""

    patch: str
    explanation: str
    workflow_suggestion: str = ""


class Verification(BaseModel):
    """What plain code found out about a proposal."""

    verdict: Verdict
    check: StepRun | None = None
    """The failed step, repeated with the patch in a fresh sandbox."""
    suite: StepRun | None = None
    """The full test suite with the patch."""
    still_failing: list[str] = []
    """Later steps that failed before as well. CI may show them next."""


class Outcome(StrEnum):
    FIXED = "fixed"
    REPORTED = "reported"
    NOT_REPRODUCED = "not reproduced"
    SUGGESTED = "suggested a workflow change"
    GAVE_UP = "gave up"
    CAPPED = "stopped at a cap"


class State(BaseModel):
    failure: Failure
    reproduction: Reproduction | None = None
    diagnosis: Diagnosis | None = None
    conversation: list[AnyMessage] = []
    proposal: Proposal | None = None
    verification: Verification | None = None
    proposals: int = 0
    spent: Spent = Spent()
    outcome: Outcome | None = None
    note: str = ""
