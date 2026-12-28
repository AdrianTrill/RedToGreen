"""Logs in as the GitHub App."""

from collections.abc import Iterator
from typing import Any

from githubkit import AppAuthStrategy, GitHub

from redtogreen.github.project import Project

FAILED_DELIVERY = 400
TIMEOUT = 60.0
"""In seconds. GitHubKit would wait forever, for example after a VPN lost the connection."""


class App:
    def __init__(self, app_id: int, private_key: str, base_url: str | None = None) -> None:
        login = AppAuthStrategy(app_id, private_key)
        self._github = GitHub(login, base_url=base_url, timeout=TIMEOUT)

    def project(self, installation: int, repository: str) -> Project:
        login = self._github.auth.as_installation(installation)
        return Project(self._github.with_auth(login), repository)

    def read_token(self, installation: int, repository: str) -> str:
        """Return a token that can only download this one repository, and only for an hour."""
        return self._github.rest.apps.create_installation_access_token(
            installation,
            data={
                "repositories": [repository.split("/")[1]],
                "permissions": {"contents": "read"},
            },
        ).parsed_data.token

    def undelivered(self) -> Iterator[tuple[int, str]]:
        """List recent webhooks that didn't arrive, as pairs of number and unique ID."""
        deliveries = self._github.rest.apps.list_webhook_deliveries(per_page=100).parsed_data
        arrived = {item.guid for item in deliveries if 0 < item.status_code < FAILED_DELIVERY}
        for item in reversed(deliveries):
            if item.guid not in arrived:
                yield item.id, item.guid

    def delivery(self, number: int) -> tuple[str, dict[str, Any]]:
        """Fetch the event name and the payload of a webhook."""
        content = self._github.rest.apps.get_webhook_delivery(number).json()
        return content["event"], content["request"]["payload"] or {}
