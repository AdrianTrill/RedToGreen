"""Forks projects into an organization that only exists for benchmarks.

Nothing is ever written to the original projects.
"""

import time
from typing import Any

from githubkit import GitHub
from githubkit.exception import RequestFailed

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

    def project(self, owner: str, name: str) -> Project:
        """Return our fork of a project, and create it if needed.

        Projects that are forks of each other share one, because GitHub allows only one per family.
        """
        try:
            source = self._github.rest.repos.get(owner, name).json()
        except RequestFailed as error:
            if error.response.status_code in GONE:
                raise ProjectGoneError(f"{owner}/{name}") from error
            raise
        family = source.get("source", source)["full_name"]
        if family not in self._known:
            self._known[family] = self._find(family) or self._create(owner, name)
        return Project(self._github, f"{self._organization}/{self._known[family]}")

    def _find(self, family: str) -> str | None:
        name = family.split("/")[1]
        try:
            found = self._github.rest.repos.get(self._organization, name).json()
        except RequestFailed as error:
            if error.response.status_code in GONE:
                return None
            raise
        same_family = found.get("source", found)["full_name"] == family
        return str(found["name"]) if same_family else None

    def _create(self, owner: str, name: str) -> str:
        created = self._github.rest.repos.create_fork(
            owner,
            name,
            data={"organization": self._organization, "default_branch_only": True},
        ).json()["name"]
        self._wait_until_ready(created)
        self._github.rest.actions.set_github_actions_permissions_repository(
            self._organization, created, data={"enabled": True, "allowed_actions": "all"}
        )
        return str(created)

    def _wait_until_ready(self, name: str) -> None:
        """GitHub fills a new fork in the background."""
        deadline = time.monotonic() + READY_SECONDS
        while time.monotonic() < deadline:
            try:
                self._github.rest.repos.list_commits(self._organization, name, per_page=1)
            except RequestFailed:
                time.sleep(5)
            else:
                return
        raise ProjectGoneError(f"The fork {name} did not become ready")
