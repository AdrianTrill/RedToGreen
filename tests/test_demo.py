"""Reproduces every planted failure, and checks that main has none."""

from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.flow.reproduce import Behavior, Reproduction, reproduce
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Sources

pytestmark = pytest.mark.docker


def _reproduce(
    client: DockerClient, demo: Path, folder: Path, branch: str, job_id: str, label: str
) -> Reproduction:
    repo = GitRepo.fetch(folder / "repo.git", str(demo), branch)
    job = parse_workflow(repo.read(".github/workflows/ci.yml")).runnable(job_id, {})
    failed = next(step for step in job.steps if step.label == label)
    return reproduce(DockerSandboxes(client), Sources(files=repo.archive()), job, failed)


@pytest.mark.parametrize(
    ("branch", "job", "step", "behavior", "clue"),
    [
        ("code-bug", "test", "Run pytest", Behavior.FAILS, "assert 1 == 2"),
        ("lint", "lint", "Run ruff check .", Behavior.FAILS, "`os` imported but unused"),
        ("dependency", "test", "Run pytest", Behavior.FAILS, "No module named 'dateutil'"),
        ("infrastructure", "test", "Fetch current rates", Behavior.FAILS, "curl: ("),
    ],
)
def test_planted_failure_is_reproduced(
    docker_client: DockerClient,
    demo_repo: Path,
    tmp_path: Path,
    branch: str,
    job: str,
    step: str,
    behavior: Behavior,
    clue: str,
) -> None:
    result = _reproduce(docker_client, demo_repo, tmp_path, branch, job, step)

    assert result.behavior == behavior
    assert clue in result.example.result.output


@pytest.mark.parametrize(
    ("job", "last_step"), [("lint", "Run ruff format --check ."), ("test", "Run pytest")]
)
def test_main_is_healthy(
    docker_client: DockerClient, demo_repo: Path, tmp_path: Path, job: str, last_step: str
) -> None:
    result = _reproduce(docker_client, demo_repo, tmp_path, "main", job, last_step)

    assert result.behavior == Behavior.PASSES


@pytest.mark.usefixtures("patient")
def test_flaky_test_is_recognized(
    docker_client: DockerClient, demo_repo: Path, tmp_path: Path
) -> None:
    result = _reproduce(docker_client, demo_repo, tmp_path, "flaky-test", "test", "Run pytest")

    assert result.behavior == Behavior.FLAKY
    assert "'sameday' == 'fan'" in result.example.result.output
