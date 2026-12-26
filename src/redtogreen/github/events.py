"""Decides what a webhook means for RedToGreen."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

BRANCH_PREFIX = "redtogreen/"


class Start(BaseModel):
    """Work on a failed workflow run."""

    repository: str
    installation: int
    branch: str
    commit: str
    run: int
    attempt: int
    workflow: str
    pull_request: int | None = None

    @property
    def id(self) -> str:
        return f"{self.repository}/run-{self.run}-{self.attempt}"

    @property
    def fix_branch(self) -> str:
        return f"{BRANCH_PREFIX}run-{self.run}-{self.attempt}"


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


def understand(event: str, payload: Mapping[str, Any]) -> Start | Resume | None:
    """Return what to do, or None for everything that is none of RedToGreen's business."""
    if event != "workflow_run" or payload.get("action") != "completed":
        return None
    received = _WorkflowRunEvent.model_validate(payload)
    run, repository = received.workflow_run, received.repository.full_name
    from_fork = run.head_repository is None or run.head_repository.full_name != repository
    if from_fork or not run.head_branch:
        return None
    if run.head_branch.startswith(BRANCH_PREFIX):
        return Resume(repository=repository, commit=run.head_sha)
    if run.conclusion != "failure":
        return None
    return Start(
        repository=repository,
        installation=received.installation.id,
        branch=run.head_branch,
        commit=run.head_sha,
        run=run.id,
        attempt=run.run_attempt,
        workflow=run.path.split("@")[0],
        pull_request=run.pull_requests[0].number if run.pull_requests else None,
    )
