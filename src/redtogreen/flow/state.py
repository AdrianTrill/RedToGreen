"""What a run knows. LangGraph saves this after every step, so a run can continue later."""

from enum import StrEnum
from typing import Literal

from langchain_core.messages import AnyMessage
from pydantic import BaseModel

from redtogreen.checks.models import Rule, Verdict
from redtogreen.flow.budget import Spent
from redtogreen.flow.job import StepRun
from redtogreen.flow.reproduce import Behavior, Reproduction
from redtogreen.github.workflow import RunnableJob, RunnableStep


class Category(StrEnum):
    CODE_BUG = "code bug"
    LINT = "formatting or linting"
    DEPENDENCY = "dependency or config"
    FLAKY = "flaky test"
    INFRASTRUCTURE = "infrastructure"


Update = dict[str, object]
"""What a step changed in the state."""

NOTHING_TO_FIX = {Category.FLAKY, Category.INFRASTRUCTURE}


class Diagnosis(BaseModel):
    category: Category
    cause: str
    same_failure: bool = True
    """Whether the sandbox shows the failure from CI, and not one of its own."""


class Problem(BaseModel):
    """One failed step. With the project's files, this is all the agent gets to know."""

    job: RunnableJob
    step: RunnableStep
    log: str = ""
    """The part of the CI log that belongs to the step."""
    reproduction: Reproduction | None = None
    diagnosis: Diagnosis | None = None

    @property
    def can_be_fixed(self) -> bool:
        """A step that passes in the sandbox may be flaky. Then any patch would seem to work."""
        fixable = self.diagnosis and self.diagnosis.category not in NOTHING_TO_FIX
        return bool(fixable) and not (self._passes_here and self.step.is_complete)

    @property
    def can_be_tested(self) -> bool:
        """Only a sandbox that shows the failure from CI can tell whether a fix works."""
        other_failure = self.diagnosis is not None and not self.diagnosis.same_failure
        return self.reproduction is not None and not self._passes_here and not other_failure

    @property
    def _passes_here(self) -> bool:
        return self.reproduction is not None and self.reproduction.behavior is Behavior.PASSES


class Suite(BaseModel):
    """The full test suite, and how it went before any change."""

    job: RunnableJob
    step: RunnableStep
    before: StepRun


class Issue(BaseModel):
    number: int
    title: str
    body: str


class TestProposal(BaseModel):
    """A test that should show the problem of an issue. Nothing in it has been checked yet."""

    __test__ = False

    patch: str
    command: str
    explanation: str


class Proposal(BaseModel):
    """What the agent hands in. Nothing in it has been checked yet."""

    patch: str
    explanation: str
    workflow_suggestion: str = ""
    sandbox_problem: str = ""
    """Why a failed step can't pass in the sandbox, although the failure from CI is fixed."""


class Verification(BaseModel):
    """What plain code found out about a proposal."""

    verdict: Verdict
    checks: list[StepRun] = []
    """The failed steps, repeated with the patch in fresh sandboxes."""
    broken: list[StepRun] = []
    """Steps that fail now but worked before."""
    suite: StepRun | None = None
    """The full test suite with the patch."""
    still_failing: list[str] = []
    """Steps that fail for another reason than the one from CI. It may show them next."""


class Review(BaseModel):
    """What a second look at the change found. It is an opinion, not a check."""

    concerns: list[str]
    can_be_merged: bool


class Accepted(BaseModel):
    """A fix that passed every check, before the agent tries to improve it."""

    proposal: Proposal
    verification: Verification
    review: Review


class Outcome(StrEnum):
    FIXED = "fixed"
    REPORTED = "reported"
    NOT_REPRODUCED = "not reproduced"
    SUGGESTED = "suggested a workflow change"
    GAVE_UP = "gave up"
    CAPPED = "stopped at a cap"


class Origin(BaseModel):
    """Where a failure came from on GitHub, and so where the answer goes."""

    repository: str
    """Such as "owner/name"."""
    installation: int
    branch: str
    """The branch that failed, which the pull request wants to change."""
    fix_branch: str
    thread: int | None = None
    """The issue or pull request where the answer goes. Without one, it goes to the commit."""


class PullRequest(BaseModel):
    number: int
    commit: str


class CiResult(BaseModel):
    """How CI went on the pull request."""

    status: Literal["passed", "failed", "missing"]
    logs: str = ""


class State(BaseModel):
    commit: str
    problems: list[Problem] = []
    """What failed in CI. For an issue, it is the test that the agent wrote."""
    issue: Issue | None = None
    test_proposal: TestProposal | None = None
    test_patch: str = ""
    """The new test, once it is confirmed that it fails."""
    tests_tried: int = 0
    origin: Origin | None = None
    pull_request: PullRequest | None = None
    ci_failures: int = 0
    suite: Suite | None = None
    conversation: list[AnyMessage] = []
    proposal: Proposal | None = None
    verification: Verification | None = None
    proposals: int = 0
    review: Review | None = None
    accepted: Accepted | None = None
    spent: Spent = Spent()
    outcome: Outcome | None = None
    note: str = ""

    @property
    def fixable(self) -> list[Problem]:
        return [problem for problem in self.problems if problem.can_be_fixed]

    @property
    def untested(self) -> list[Problem]:
        """The failures whose fix only CI can check."""
        return [problem for problem in self.fixable if not problem.can_be_tested]


SAVED_TYPES = (
    Accepted,
    Category,
    CiResult,
    Issue,
    Origin,
    Outcome,
    Problem,
    Proposal,
    PullRequest,
    Review,
    Rule,
    Spent,
    Suite,
    TestProposal,
    Verification,
)
"""The only types that LangGraph may create when it reads a saved run from the database."""
