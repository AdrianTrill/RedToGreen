"""Reproduces every planted failure, and checks that main has none."""

from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.flow.reproduce import Behavior, Reproduction, reproduce
from redtogreen.github.workflow import Workflow, parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import open_sandbox

pytestmark = pytest.mark.docker


def _reproduce(
    client: DockerClient, demo: Path, folder: Path, branch: str, job: str, step: str
) -> Reproduction:
    repo = GitRepo.fetch(folder / "repo.git", str(demo), branch)
    workflow: Workflow = parse_workflow(repo.read(".github/workflows/ci.yml"))
    with open_sandbox(client, repo.archive(), python=workflow.jobs[job].python) as sandbox:
        return reproduce(sandbox, workflow, job, step)


@pytest.mark.parametrize(
    ("branch", "job", "step", "behavior", "clue"),
    [
        ("code-bug", "test", "Run pytest", Behavior.FAILS, "assert 1 == 2"),
        ("lint", "lint", "Run ruff check .", Behavior.FAILS, "`os` imported but unused"),
        ("dependency", "test", "Run pytest", Behavior.FAILS, "No module named 'dateutil'"),
        ("flaky-test", "test", "Run pytest", Behavior.FLAKY, "'sameday' == 'fan'"),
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
    assert clue in next(attempt.output for attempt in result.attempts if not attempt.passed)


@pytest.mark.parametrize(
    ("job", "last_step"), [("lint", "Run ruff format --check ."), ("test", "Run pytest")]
)
def test_main_is_healthy(
    docker_client: DockerClient, demo_repo: Path, tmp_path: Path, job: str, last_step: str
) -> None:
    result = _reproduce(docker_client, demo_repo, tmp_path, "main", job, last_step)

    assert result.behavior == Behavior.PASSES
