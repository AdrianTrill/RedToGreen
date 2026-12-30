"""A bare git repository on the host.

Files are never checked out here. They stay in git's storage and only leave it as an archive for
the sandbox, so a repository can't use links, hooks or filters to reach the host.
"""

import base64
import io
import os
import re
import subprocess
import tarfile
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self, cast

HEAD = "HEAD^{tree}"
NO_BLOB = "0" * 40
DOWNLOAD_ATTEMPTS = 3
CONNECTION_LOST = re.compile(r"RPC failed|early EOF|unexpected disconnect|unable to access")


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
    def __init__(self, path: Path, original: str = HEAD) -> None:
        self._path = path
        self._original = original
        """The tree that patches are compared with."""

    @classmethod
    def fetch(cls, path: Path, url: str, revision: str, token: str = "") -> Self:
        """Download a single commit without its history, which could contain a later fix."""
        if url.startswith("-") or revision.startswith("-"):
            raise GitError("A name that starts with a dash could be read as an option")
        repo = cls._create(path)
        for attempts_left in reversed(range(DOWNLOAD_ATTEMPTS)):
            try:
                repo._git("fetch", "--quiet", "--no-tags", "--depth=1", url, revision, token=token)
                break
            except GitError as error:
                if not attempts_left or not CONNECTION_LOST.search(str(error)):
                    raise
        # A tag can be an object of its own that points to the commit.
        commit = repo._git("rev-parse", "FETCH_HEAD^{commit}").decode().strip()
        repo._git("update-ref", "HEAD", commit)
        return repo

    @classmethod
    def from_pack(cls, path: Path, pack: bytes, tree: str) -> Self:
        """Create a repository from the files of a tree, as `git pack-objects` packs them."""
        repo = cls._create(path)
        repo._git("index-pack", "--stdin", stdin=pack)
        repo.start_from(tree)
        return repo

    @classmethod
    def _create(cls, path: Path) -> Self:
        path.mkdir(parents=True)
        repo = cls(path)
        repo._git("init", "--bare", "--quiet")
        # Keep every file in archives, even those the project leaves out of its releases.
        (path / "info").mkdir(exist_ok=True)
        (path / "info" / "attributes").write_text("* -export-ignore -export-subst\n")
        return repo

    @classmethod
    def open(cls, path: Path, url: str, commit: str, token: str = "") -> Self:
        """Reuse the repository at this path, or download it if it isn't there."""
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent, prefix="download-") as folder:
                download = cls.fetch(Path(folder) / path.name, url, commit, token)
                # Another run may have been faster. Then its download is just as good.
                with suppress(OSError):
                    download.path.rename(path)
        return cls(path)

    @property
    def path(self) -> Path:
        return self._path

    def tag(self, name: str) -> None:
        self._git("update-ref", f"refs/tags/{name}", "HEAD")

    @property
    def commit(self) -> str:
        return self._git("rev-parse", "HEAD").decode().strip()

    def files(self) -> list[str]:
        return self._git("ls-tree", "-r", "-z", "--name-only", self._original).decode().split("\0")

    def list_folder(self, path: str, tree: str = "") -> list[str]:
        names = self._git(
            "ls-tree", "--name-only", tree or self._original, "--", f"{path.rstrip('/')}/"
        )
        return names.decode().splitlines()

    def read(self, path: str, tree: str = "") -> str:
        return self._git("cat-file", "blob", f"{tree or self._original}:{path}").decode()

    def find(self, path: str) -> str | None:
        """Read a text file, or return None if there is none with this path."""
        try:
            return self.read(path)
        except (GitError, UnicodeDecodeError):
            return None

    def python_files(self) -> dict[str, str]:
        """Read all Python files at once. Asking git for each one would take minutes."""
        files: dict[str, str] = {}
        with tarfile.open(fileobj=io.BytesIO(self.archive())) as archive:
            for entry in archive:
                content = archive.extractfile(entry) if entry.name.endswith(".py") else None
                if content:
                    files[entry.name] = content.read().decode(errors="replace")
        return files

    def archive(self, tree: str = "") -> bytes:
        return self._git("archive", "--format=tar", tree or self._original)

    def apply(self, patch: str) -> str:
        """Apply a patch to the fetched commit and return the ID of the resulting tree.

        The ID stands for the exact contents of all files, so the tree that was checked, the one
        that was tested and the one in the pull request can be compared.
        """
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", self._original, index=index)
            self._git("apply", "--cached", "-", index=index, stdin=patch.encode())
            return self._git("write-tree", index=index).decode().strip()

    def with_patch(self, patch: str) -> Self:
        """Return a view of this repository in which the patch belongs to the original project."""
        return type(self)(self._path, self.apply(patch))

    def replace(self, tree: str, files: Mapping[str, bytes | None]) -> str:
        """Return the ID of a tree with some files written, or deleted if they are None."""
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", tree, index=index)
            lines = []
            for path, content in files.items():
                if content is None:
                    lines.append(f"0 {NO_BLOB}\t{path}")
                else:
                    blob = self._git("hash-object", "-w", "--stdin", stdin=content).decode().strip()
                    lines.append(f"100644 {blob}\t{path}")
            entries = "\n".join(lines).encode()
            self._git("update-index", "--index-info", index=index, stdin=entries)
            return self._git("write-tree", index=index).decode().strip()

    def start_from(self, tree: str) -> None:
        """Make a tree the original project, as a commit without any history."""
        identity = ["-c", "user.name=redtogreen", "-c", "user.email=redtogreen@localhost"]
        commit = self._git(*identity, "commit-tree", tree, "-m", "start").decode().strip()
        self._git("update-ref", "HEAD", commit)

    def diff(self, tree: str) -> str:
        """Describe the changes from the fetched commit to a tree. Renames count as delete + add."""
        return self._git("diff", "--no-renames", "--no-color", self._original, tree).decode()

    @property
    def original_tree(self) -> str:
        return self._git("rev-parse", self._original).decode().strip()

    def changed_files(self, tree: str) -> list[ChangedFile]:
        """List the files that differ between the fetched commit and a tree."""
        fields = self._git("diff-tree", "-r", "-z", "--no-renames", self._original, tree).split(
            b"\0"
        )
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
                # Give up if nearly nothing arrives for a minute. The download is tried again then.
                "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
                "GIT_HTTP_LOW_SPEED_TIME": "60",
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
