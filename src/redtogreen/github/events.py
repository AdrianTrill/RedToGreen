"""Decides what a webhook means for RedToGreen."""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

BRANCH_PREFIX = "redtogreen/"
LABEL = "redtogreen"


class FailedRun(BaseModel):
    """Work on a failed workflow run."""

    kind: Literal["run"] = "run"
    repository: str
    installation: int
    branch: str
    commit: str
    run: int
    attempt: int
    workflow: str
    pull_request: int | None = None

    @property
    def name(self) -> str:
        return f"run-{self.run}-{self.attempt}"


class LabeledIssue(BaseModel):
    """Work on an issue that someone labeled."""

    kind: Literal["issue"] = "issue"
    repository: str
    installation: int
    branch: str
    """The default branch, which the fix is for."""
    number: int
    title: str
    body: str
    labeled_at: datetime

    @property
    def name(self) -> str:
        return f"issue-{self.number}-{self.labeled_at:%Y%m%d%H%M%S}"


Start = Annotated[FailedRun | LabeledIssue, Field(discriminator="kind")]


def run_id(start: Start) -> str:
    return f"{start.repository}/{start.name}"


def fix_branch(start: Start) -> str:
    return f"{BRANCH_PREFIX}{start.name}"


class Resume(BaseModel):
    """CI has finished on a commit that RedToGreen may be waiting for."""

    repository: str
    commit: str


class _Repository(BaseModel):
    full_name: str


class _Number(BaseModel):
    number: int


class _Installation(BaseModel):
    id: int


class _WorkflowRun(BaseModel):
    id: int
    run_attempt: int
    conclusion: str | None
    head_branch: str | None
    head_sha: str
    head_repository: _Repository | None
    path: str
    pull_requests: list[_Number]


class _WorkflowRunEvent(BaseModel):
    action: str
    workflow_run: _WorkflowRun
    repository: _Repository
    installation: _Installation


class _Label(BaseModel):
    name: str


class _DefaultBranch(_Repository):
    default_branch: str


class _Issue(BaseModel):
    number: int
    title: str
    body: str | None
    updated_at: datetime


class _IssueEvent(BaseModel):
    label: _Label
    issue: _Issue
    repository: _DefaultBranch
    installation: _Installation


def understand(event: str, payload: Mapping[str, Any]) -> FailedRun | LabeledIssue | Resume | None:
    """Return what to do, or None for everything that is none of RedToGreen's business."""
    match event, payload.get("action"):
        case "workflow_run", "completed":
            return _understand_run(payload)
        case "issues", "labeled":
            return _understand_issue(payload)
    return None


def _understand_issue(payload: Mapping[str, Any]) -> LabeledIssue | None:
    """Only people with triage rights can set a label, so this is a request from the team."""
    received = _IssueEvent.model_validate(payload)
    if received.label.name != LABEL:
        return None
    return LabeledIssue(
        repository=received.repository.full_name,
        installation=received.installation.id,
        branch=received.repository.default_branch,
        number=received.issue.number,
        title=received.issue.title,
        body=received.issue.body or "",
        labeled_at=received.issue.updated_at,
    )


def _understand_run(payload: Mapping[str, Any]) -> FailedRun | Resume | None:
    received = _WorkflowRunEvent.model_validate(payload)
    run, repository = received.workflow_run, received.repository.full_name
    from_fork = run.head_repository is None or run.head_repository.full_name != repository
    if from_fork or not run.head_branch:
        return None
    if run.head_branch.startswith(BRANCH_PREFIX):
        return Resume(repository=repository, commit=run.head_sha)
    if run.conclusion != "failure":
        return None
    return FailedRun(
        repository=repository,
        installation=received.installation.id,
        branch=run.head_branch,
        commit=run.head_sha,
        run=run.id,
        attempt=run.run_attempt,
        workflow=run.path.split("@")[0],
        pull_request=run.pull_requests[0].number if run.pull_requests else None,
    )
