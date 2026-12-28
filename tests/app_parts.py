"""What the tests of the App share: its events, and a store that shows what is in it."""

from collections.abc import Mapping
from typing import Any

from redtogreen.github.store import Status, Store
from tests.fake_github import REPOSITORY

RUN = 7
RUN_ID = f"{REPOSITORY}/run-{RUN}-1"
FIX_BRANCH = f"redtogreen/run-{RUN}-1"


class WatchedStore(Store):
    def statuses(self) -> dict[str, Status]:
        with self._pool.connection() as connection:
            rows = connection.execute("SELECT id, status FROM runs").fetchall()
        return {row["id"]: Status(row["status"]) for row in rows}


def event_of_run(
    commit: str, branch: str = "code-bug", changes: Mapping[str, object] | None = None
) -> dict[str, Any]:
    run = {
        "id": RUN,
        "run_attempt": 1,
        "conclusion": "failure",
        "head_branch": branch,
        "head_sha": commit,
        "head_repository": {"full_name": REPOSITORY},
        "path": ".github/workflows/ci.yml",
        "pull_requests": [],
    }
    return {
        "action": "completed",
        "workflow_run": {**run, **(changes or {})},
        "repository": {"full_name": REPOSITORY},
        "installation": {"id": 1},
    }


def event_of_issue(label: str = "redtogreen") -> dict[str, Any]:
    return {
        "action": "labeled",
        "label": {"name": label},
        "issue": {
            "number": 12,
            "title": "Small parcels are too cheap, says @boss",
            "body": "A parcel of 1.2 kg is billed as 1 kg. Every started kilogram should count.",
            "updated_at": "2026-12-27T10:00:00Z",
        },
        "repository": {"full_name": REPOSITORY, "default_branch": "no-test"},
        "installation": {"id": 1},
    }
