"""What the flow needs from a sandbox. Docker provides it for the App, Harbor for a benchmark."""

from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Protocol

from redtogreen.sandbox.models import CommandResult, Limits, Sources


class Sandbox(Protocol):
    @property
    def workspace(self) -> str:
        """The folder that holds the project."""

    @property
    def scratch(self) -> str:
        """A folder for RedToGreen's own files, outside the project."""

    def run(
        self,
        command: str,
        *,
        seconds: float | None = None,
        env: Mapping[str, str] | None = None,
        folder: str = "",
    ) -> CommandResult:
        """Run a command with `bash -e` in a folder of the project."""

    def upload(self, path: str, content: bytes) -> CommandResult:
        """Write a file with the rights of the user in the sandbox."""

    def download(self, path: str) -> bytes | None:
        """Read a file, or return None if it is missing, too large or not a regular file."""


class Sandboxes(Protocol):
    def open(
        self, sources: Sources, *, python: str = "3.12", limits: Limits | None = None
    ) -> AbstractContextManager[Sandbox]:
        """Start with exactly these sources, whatever happened in earlier sandboxes."""
