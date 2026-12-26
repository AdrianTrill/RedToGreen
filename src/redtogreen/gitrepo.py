"""A bare git repository on the host.

Files are never checked out here. They stay in git's storage and only leave it as an archive for
the sandbox, so a repository can't use links, hooks or filters to reach the host.
"""

import base64
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self, cast

ORIGINAL = "HEAD^{tree}"


def _login(token: str) -> dict[str, str]:
    """Pass a GitHub token in the environment, because arguments are visible to other processes."""
    login = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {login}",
    }


class GitError(Exception):
    """A git command failed. The message is git's own."""


FileMode = Literal["100644", "100755", "120000"]


@dataclass(frozen=True)
class ChangedFile:
    path: str
    mode: FileMode
    blob: str | None
    """The ID of the new content, or None if the file is deleted."""
    content: bytes | None


class GitRepo:
    def __init__(self, path: Path) -> None:
        self._path = path

    @classmethod
    def fetch(cls, path: Path, url: str, revision: str, token: str = "") -> Self:
        """Download a single commit without its history, which could contain a later fix."""
        path.mkdir(parents=True)
        repo = cls(path)
        repo._git("init", "--bare", "--quiet")
        # Keep every file in archives, even those the project leaves out of its releases.
        (path / "info").mkdir(exist_ok=True)
        (path / "info" / "attributes").write_text("* -export-ignore -export-subst\n")
        repo._git("fetch", "--quiet", "--no-tags", "--depth=1", url, revision, token=token)
        repo._git("update-ref", "HEAD", "FETCH_HEAD")
        return repo

    @classmethod
    def open(cls, path: Path, url: str, commit: str, token: str = "") -> Self:
        """Reuse the repository at this path, or download it if it isn't there."""
        if not path.exists():
            partial = path.with_name(f"{path.name}.partial")
            shutil.rmtree(partial, ignore_errors=True)
            cls.fetch(partial, url, commit, token)
            partial.rename(path)
        return cls(path)

    @property
    def commit(self) -> str:
        return self._git("rev-parse", "HEAD").decode().strip()

    def list_folder(self, path: str) -> list[str]:
        names = self._git("ls-tree", "--name-only", "HEAD", "--", f"{path.rstrip('/')}/")
        return names.decode().splitlines()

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

    @property
    def original_tree(self) -> str:
        return self._git("rev-parse", ORIGINAL).decode().strip()

    def changed_files(self, tree: str) -> list[ChangedFile]:
        """List the files that differ between the fetched commit and a tree."""
        fields = self._git("diff-tree", "-r", "-z", "--no-renames", ORIGINAL, tree).split(b"\0")
        changes: list[ChangedFile] = []
        for details, path in zip(fields[::2], fields[1::2], strict=False):
            old_mode, mode, _, blob, status = details.decode().removeprefix(":").split(" ")
            deleted = status == "D"
            changes.append(
                ChangedFile(
                    path=path.decode(),
                    mode=cast("FileMode", old_mode if deleted else mode),
                    blob=None if deleted else blob,
                    content=None if deleted else self._git("cat-file", "blob", blob),
                )
            )
        return changes

    def _git(
        self, *arguments: str, index: str = "", stdin: bytes | None = None, token: str = ""
    ) -> bytes:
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
                **(_login(token) if token else {}),
            },
            input=stdin,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            raise GitError(result.stderr.decode(errors="replace").strip())
        return result.stdout
