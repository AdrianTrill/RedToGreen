import io
import subprocess
import tarfile
from pathlib import Path

import pytest

from redtogreen.gitrepo import GitError, GitRepo


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A repository with a broken commit, followed by the commit that fixes it."""
    folder = tmp_path / "origin"
    folder.mkdir()
    _git(folder, "init", "--quiet", "--initial-branch=main")
    (folder / ".gitattributes").write_text("tests export-ignore\n")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_app.py").write_text("def test_app(): ...\n")
    for text in ("broken", "fixed"):
        (folder / "app.py").write_text(f"{text}\n")
        _git(folder, "add", "--all")
        _git(folder, "commit", "--quiet", f"--message={text}")
    return folder


def _git(folder: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    command = ["git", *identity, *arguments]
    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout


def test_only_the_requested_commit_is_downloaded(origin: Path, tmp_path: Path) -> None:
    broken, fixed = _git(origin, "rev-parse", "main~1", "main").split()

    repo = GitRepo.fetch(tmp_path / "repo.git", str(origin), broken)

    assert repo.commit == broken
    assert repo.read("app.py") == "broken\n"
    with pytest.raises(subprocess.CalledProcessError):
        _git(tmp_path / "repo.git", "cat-file", "-e", fixed)


def test_archive_keeps_files_that_releases_leave_out(origin: Path, tmp_path: Path) -> None:
    repo = GitRepo.fetch(tmp_path / "repo.git", str(origin), "main")

    with tarfile.open(fileobj=io.BytesIO(repo.archive())) as archive:
        assert "tests/test_app.py" in archive.getnames()


def test_missing_revision_is_reported(origin: Path, tmp_path: Path) -> None:
    with pytest.raises(GitError, match="missing"):
        GitRepo.fetch(tmp_path / "repo.git", str(origin), "missing")
