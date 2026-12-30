import io
import subprocess
import tarfile
from collections.abc import Mapping
from pathlib import Path

from redtogreen.benchmark.ci_cases import Case
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Sources

LOG = """\
##[group]Run {command}
##[endgroup]
{output}
##[error]Process completed with exit code 1.
"""


def sources_of(files: Mapping[str, str]) -> Sources:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, text in files.items():
            content = text.encode()
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return Sources(files=buffer.getvalue())


def case_of(demo: Path, branch: str, job: str, command: str, output: str = "") -> Case:
    show = ["git", "-C", str(demo), "show", f"{branch}:.github/workflows/ci.yml"]
    parse = ["git", "-C", str(demo), "rev-parse", branch]
    return Case(
        id="1",
        owner="owner",
        name="demo",
        commit=subprocess.run(parse, check=True, capture_output=True, text=True).stdout.strip(),
        workflow_path=".github/workflows/ci.yml",
        workflow=subprocess.run(show, check=True, capture_output=True, text=True).stdout,
        logs={job: LOG.format(command=command, output=output)},
    )


def repo_of(folder: Path, files: Mapping[str, str]) -> GitRepo:
    """Create a project with these files, and fetch it as RedToGreen does."""
    origin = folder / "origin"
    for name, content in files.items():
        (origin / name).parent.mkdir(parents=True, exist_ok=True)
        (origin / name).write_text(content)
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    for command in (
        ["init", "--quiet", "--initial-branch=main"],
        ["add", "--all"],
        [*identity, "commit", "--quiet", "--message=start"],
    ):
        subprocess.run(["git", *command], cwd=origin, check=True)
    return GitRepo.fetch(folder / "repo.git", str(origin), "main")
