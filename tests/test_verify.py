"""Checks how a patch is judged after it ran in the sandbox."""

from collections.abc import Callable
from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.results import TestCounts
from redtogreen.flow.reproduce import reproduce
from redtogreen.flow.state import Problem, Suite, Verification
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
    def judge(
        steps: dict[int, tuple[str, str]], created: str, excuse: str = "", log: str = ""
    ) -> Verification:
        """Repair the last step, which is also the test suite, with a patch that creates a file."""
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
        step = job.steps[-1]
        before = reproduce(sandboxes, Sources(files=repo.archive()), job, step, log)
        problem = Problem(job=job, step=step, reproduction=before)
        suite = Suite(job=job, step=step, before=before.example)
        patch = repo.diff(repo.replace(repo.original_tree, {created: b"here = 1\n"}))
        return verify(sandboxes, repo, [problem], lambda: suite, patch, Limits, tmp_path, excuse)

    return judge


def test_steps_with_the_same_name_are_told_apart(judge: Judge) -> None:
    """One of them never works, so it isn't the patch that broke it."""
    steps = {0: ("Check", "true"), 1: ("Check", "false"), 2: ("Find", "test -e found.txt")}

    assert judge(steps, created="found.txt").verdict.rejections == []


def test_test_that_could_not_be_loaded_before_is_not_broken_by_the_patch(judge: Judge) -> None:
    script = """
pip install --quiet pytest
printf 'import needed\\ndef test_docker(): assert not "installed here"\\n' > test_hidden.py
PYTHONPATH=. pytest test_hidden.py
"""

    result = judge(
        {0: ("Test", script)}, created="needed.py", log="ERROR test_hidden.py - ModuleNotFoundError"
    )

    assert result.verdict.rejections == []
    assert result.checks[0].tests == {"test_hidden::test_docker": TestCounts(ran=1, failed=1)}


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
