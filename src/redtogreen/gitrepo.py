"""A bare git repository on the host.

Files are never checked out here. They stay in git's storage and only leave it as an archive for
the sandbox, so a repository can't use links, hooks or filters to reach the host.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Self

ORIGINAL = "HEAD^{tree}"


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

    @classmethod
    def open(cls, path: Path, url: str, commit: str) -> Self:
        """Reuse the repository at this path, or download it if it isn't there."""
        if not path.exists():
            partial = path.with_name(f"{path.name}.partial")
            shutil.rmtree(partial, ignore_errors=True)
            cls.fetch(partial, url, commit)
            partial.rename(path)
        return cls(path)

    @property
    def commit(self) -> str:
        return self._git("rev-parse", "HEAD").decode().strip()

    def read(self, path: str, tree: str = ORIGINAL) -> str:
        return self._git("cat-file", "blob", f"{tree}:{path}").decode()

    def archive(self, tree: str = ORIGINAL) -> bytes:
        return self._git("archive", "--format=tar", tree)

    def apply(self, patch: str) -> str:
        """Apply a patch to the fetched commit and return the ID of the resulting tree.

        The ID stands for the exact contents of all files, so the tree that was checked, the one
        that was tested and the one in the pull request can be compared.
        """
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", ORIGINAL, index=index)
            self._git("apply", "--cached", "-", index=index, stdin=patch.encode())
            return self._git("write-tree", index=index).decode().strip()

    def diff(self, tree: str) -> str:
        """Describe the changes from the fetched commit to a tree. Renames count as delete + add."""
        return self._git("diff", "--no-renames", "--no-color", ORIGINAL, tree).decode()

    def _git(self, *arguments: str, index: str | None = None, stdin: bytes | None = None) -> bytes:
        """Run git without the user's settings, which could add filters or credentials."""
        result = subprocess.run(
            ["git", *arguments],
            cwd=self._path,
            env={
                "PATH": os.environ["PATH"],
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                **({"GIT_INDEX_FILE": index} if index else {}),
            },
            input=stdin,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise GitError(result.stderr.decode(errors="replace").strip())
        return result.stdout
