import io
import os
import shutil
import subprocess
import tarfile
from concurrent.futures import ThreadPoolExecutor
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


def test_dropped_connection_is_tried_again(
    origin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first two downloads break off, as they do on a bad connection."""
    script = tmp_path / "bin" / "git"
    script.parent.mkdir()
    script.write_text(f"""#!/bin/sh
case "$1" in fetch)
    echo x >> {tmp_path}/downloads
    [ "$(wc -l < {tmp_path}/downloads)" -gt 2 ] || {{ echo "fatal: early EOF" >&2; exit 128; }}
esac
exec {shutil.which("git")} "$@"
""")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{script.parent}:{os.environ['PATH']}")

    assert GitRepo.fetch(tmp_path / "repo.git", str(origin), "main").read("app.py") == "fixed\n"


def test_missing_revision_is_reported(origin: Path, tmp_path: Path) -> None:
    with pytest.raises(GitError, match="missing"):
        GitRepo.fetch(tmp_path / "repo.git", str(origin), "missing")


def test_files_are_replaced_without_a_checkout(origin: Path, tmp_path: Path) -> None:
    repo = GitRepo.fetch(tmp_path / "repo.git", str(origin), "main")

    tree = repo.replace("HEAD^{tree}", {"app.py": None, "new/file.py": b"new\n"})

    assert [(file.path, file.content) for file in repo.changed_files(tree)] == [
        ("app.py", None),
        ("new/file.py", b"new\n"),
    ]


def test_project_can_start_from_a_changed_tree(origin: Path, tmp_path: Path) -> None:
    repo = GitRepo.fetch(tmp_path / "repo.git", str(origin), "main")

    repo.start_from(repo.replace("HEAD^{tree}", {"app.py": b"changed\n"}))

    assert repo.read("app.py") == "changed\n"
    assert repo.changed_files("HEAD^{tree}") == []


def test_several_runs_can_download_the_same_project_at_once(origin: Path, tmp_path: Path) -> None:
    path = tmp_path / "cache" / "project.git"

    def download(_: int) -> str:
        return GitRepo.open(path, str(origin), "main").commit

    with ThreadPoolExecutor(8) as pool:
        commits = set(pool.map(download, range(8)))

    assert len(commits) == 1
    assert [found.name for found in path.parent.iterdir()] == ["project.git"]
