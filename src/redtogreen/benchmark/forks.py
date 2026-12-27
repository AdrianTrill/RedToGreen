"""Forks projects into an organization that only exists for benchmarks.

Nothing is ever written to the original projects.
"""

import threading
import time
from collections.abc import Mapping
from typing import Any

from githubkit import GitHub
from githubkit.exception import RateLimitExceeded, RequestFailed

from redtogreen.github.project import Project

GONE = {404, 403, 451}
READY_SECONDS = 180


class ProjectGoneError(Exception):
    """The project was deleted, made private or blocked."""


class Forks:
    def __init__(self, github: GitHub[Any], organization: str) -> None:
        self._github = github
        self._organization = organization
        self._known: dict[str, str] = {}
        self._lock = threading.Lock()

    def project(self, owner: str, name: str) -> Project:
        """Return our fork of a project, and create it if needed.

        Projects that are forks of each other share one, because GitHub allows only one per family.
        """
        source = self._look_up(owner, name)
        if source is None:
            raise ProjectGoneError(f"{owner}/{name}")
        family = source.get("source", source)["full_name"]
        with self._lock:
            if family not in self._known:
                fork = self._find(family) or self._create(owner, name)
                self._switch_on_ci(fork)
                self._known[family] = fork
        return Project(self._github, f"{self._organization}/{self._known[family]}")

    def _find(self, family: str) -> str | None:
        found = self._look_up(self._organization, family.split("/")[1])
        if found is None or found.get("source", found)["full_name"] != family:
            return None
        return str(found["name"])

    def _look_up(self, owner: str, name: str) -> Mapping[str, Any] | None:
        """Return what GitHub says about a repository, or None if it's gone."""
        try:
            return self._github.rest.repos.get(owner, name).json()
        except RateLimitExceeded:
            # GitHub also answers 403 to a client that asks too often.
            raise
        except RequestFailed as error:
            if error.response.status_code in GONE:
                return None
            raise

    def _create(self, owner: str, name: str) -> str:
        created = self._github.rest.repos.create_fork(
            owner,
            name,
            data={"organization": self._organization, "default_branch_only": True},
        ).json()["name"]
        self._wait_until_ready(created)
        return str(created)

    def _switch_on_ci(self, name: str) -> None:
        """GitHub switches workflows off in new forks."""
        self._github.rest.actions.set_github_actions_permissions_repository(
            self._organization, name, data={"enabled": True, "allowed_actions": "all"}
        )

    def _wait_until_ready(self, name: str) -> None:
        """GitHub fills a new fork in the background."""
        deadline = time.monotonic() + READY_SECONDS
        while True:
            try:
                self._github.rest.repos.list_commits(self._organization, name, per_page=1)
            except RequestFailed:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(5)
            else:
                return
