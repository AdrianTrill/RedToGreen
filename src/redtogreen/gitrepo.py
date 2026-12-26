"""A bare git repository on the host.

Files are never checked out here. They stay in git's storage and only leave it as an archive for
the sandbox, so a repository can't use links, hooks or filters to reach the host.
"""

import os
import subprocess
from pathlib import Path
from typing import Self


class GitError(Exception):
    """A git command failed. The message is git's own."""


class GitRepo:
    def __init__(self, path: Path) -> None:
        self._path = path

    @classmethod
    def fetch(cls, path: Path, url: str, revision: str) -> Self:
        """Download a single commit without its history, which could contain a later fix."""
        path.mkdir(parents=True)
        repo = cls(path)
        repo._git("init", "--bare", "--quiet")
        # Keep every file in archives, even those the project leaves out of its releases.
        (path / "info").mkdir(exist_ok=True)
        (path / "info" / "attributes").write_text("* -export-ignore -export-subst\n")
        repo._git("fetch", "--quiet", "--no-tags", "--depth=1", url, revision)
        repo._git("update-ref", "HEAD", "FETCH_HEAD")
        return repo

    @property
    def commit(self) -> str:
        return self._git("rev-parse", "HEAD").decode().strip()

    def read(self, path: str) -> str:
        return self._git("cat-file", "blob", f"HEAD:{path}").decode()

    def archive(self) -> bytes:
        return self._git("archive", "--format=tar", "HEAD^{tree}")

    def _git(self, *arguments: str) -> bytes:
        """Run git without the user's settings, which could add filters or credentials."""
        result = subprocess.run(
            ["git", *arguments],
            cwd=self._path,
            env={
                "PATH": os.environ["PATH"],
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
            },
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise GitError(result.stderr.decode(errors="replace").strip())
        return result.stdout
