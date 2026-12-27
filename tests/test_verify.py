"""Checks how a patch is judged after it ran in the sandbox."""

from collections.abc import Callable
from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.checks.models import Rejection, Rule
from redtogreen.flow.reproduce import reproduce
from redtogreen.flow.state import Problem, Verification
from redtogreen.flow.verify import verify
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Limits, Sources

pytestmark = pytest.mark.docker

NEEDS_FILE_AND_DOCKER = """
test -e found.txt || { echo "error: found.txt is missing"; exit 1; }
echo "error: Docker is missing"
exit 1
"""

Judge = Callable[..., Verification]


@pytest.fixture
def judge(docker_client: DockerClient, demo_repo: Path, tmp_path: Path) -> Judge:
    def judge(steps: dict[int, tuple[str, str]], created: str, excuse: str = "") -> Verification:
        """Repair the last step with a patch that creates one file."""
        repo = GitRepo.fetch(tmp_path / "repo.git", str(demo_repo), "main")
        sandboxes = DockerSandboxes(docker_client)
        job = RunnableJob(
            id="ci",
            name="ci",
            python="3.12",
            runner="ubuntu-latest",
            steps=[
                RunnableStep(number=number, label=label, command=command)
                for number, (label, command) in steps.items()
            ],
        )
        before = reproduce(sandboxes, Sources(files=repo.archive()), job, job.steps[-1])
        problem = Problem(job=job, step=job.steps[-1], reproduction=before)
        patch = repo.diff(repo.replace(repo.original_tree, {created: b"here\n"}))
        return verify(sandboxes, repo, [problem], lambda: None, patch, Limits, tmp_path, excuse)

    return judge


def test_steps_with_the_same_name_are_told_apart(judge: Judge) -> None:
    """One of them never works, so it isn't the patch that broke it."""
    steps = {0: ("Check", "true"), 1: ("Check", "false"), 2: ("Find", "test -e found.txt")}

    assert judge(steps, created="found.txt").verdict.rejections == []


@pytest.mark.parametrize(
    ("created", "excuse", "accepted"),
    [
        ("found.txt", "There is no Docker here.", True),
        ("found.txt", "", False),
        ("other.txt", "There is no Docker here.", False),
    ],
)
def test_sandbox_is_only_an_excuse_once_the_failure_from_ci_is_gone(
    judge: Judge, created: str, excuse: str, accepted: bool
) -> None:
    result = judge({0: ("Check", NEEDS_FILE_AND_DOCKER)}, created, excuse)

    rejected = [Rejection(rule=Rule.NOT_FIXED, detail="ci: Check")]
    assert result.verdict.rejections == ([] if accepted else rejected)
    assert result.still_failing == ["ci: Check"], "a person has to hear about it"
