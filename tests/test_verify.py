"""Checks how a patch is judged after it ran in the sandbox."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.results import TestCounts
from redtogreen.flow.reproduce import reproduce, run_until
from redtogreen.flow.state import Problem, Suite, Verification
from redtogreen.flow.verify import verify
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Limits, Sources
from redtogreen.sandbox.container import DockerSandbox

pytestmark = pytest.mark.docker

NEEDS_FILE_AND_DOCKER = """
test -e found.txt || { echo "error: found.txt is missing"; exit 1; }
echo "error: Docker is missing"
exit 1
"""
NEEDS_DOCKER_FIRST = """
echo "error: Docker is missing"
test -e found.txt || echo "error: found.txt is missing"
exit 1
"""

Judge = Callable[..., Verification]


class LosesConnection(DockerSandboxes):
    """One of its sandboxes has no network. A marker file stands for that."""

    def __init__(self, client: DockerClient, offline: int) -> None:
        super().__init__(client)
        self._offline = offline
        self._opened = 0

    @contextmanager
    def open(
        self, sources: Sources, *, python: str = "3.12", limits: Limits | None = None
    ) -> Iterator[DockerSandbox]:
        self._opened += 1
        with super().open(sources, python=python, limits=limits) as sandbox:
            if self._opened == self._offline:
                sandbox.run("touch ~/offline")
            yield sandbox


def _job(name: str, steps: list[tuple[str, str]]) -> RunnableJob:
    return RunnableJob(
        id=name,
        name=name,
        python="3.12",
        runner="ubuntu-latest",
        steps=[
            RunnableStep(number=number, label=label, command=command)
            for number, (label, command) in enumerate(steps)
        ],
    )


@pytest.fixture
def judge(docker_client: DockerClient, demo_repo: Path, tmp_path: Path) -> Judge:
    def judge(
        steps: list[tuple[str, str]],
        created: str,
        *,
        excuse: str = "",
        log: str = "",
        suite: str = "",
        offline: int = 0,
    ) -> Verification:
        """Repair the last step with a patch that creates a file.

        It is also the test suite, unless another command is given for that.
        """
        repo = GitRepo.fetch(tmp_path / "repo.git", str(demo_repo), "main")
        sources = Sources(files=repo.archive())
        sandboxes = LosesConnection(docker_client, offline)
        job = _job("ci", steps)
        step = job.steps[-1]
        before = reproduce(sandboxes, sources, job, step, log)
        problem = Problem(job=job, step=step, log=log, reproduction=before)
        known = Suite(job=job, step=step, before=before.example)
        if suite:
            tests = _job("tests", [("Test", suite)])
            run = run_until(sandboxes, sources, tests, tests.steps[0], Limits())
            known = Suite(job=tests, step=tests.steps[0], before=run)
        patch = repo.diff(repo.replace(repo.original_tree, {created: b"here = 1\n"}))
        return verify(sandboxes, repo, [problem], lambda: known, patch, Limits, tmp_path, excuse)

    return judge


def test_steps_with_the_same_name_are_told_apart(judge: Judge) -> None:
    """One of them never works, so it isn't the patch that broke it."""
    steps = [("Check", "true"), ("Check", "false"), ("Find", "test -e found.txt")]

    assert judge(steps, created="found.txt").verdict.rejections == []


def test_test_that_could_not_be_loaded_before_is_not_broken_by_the_patch(judge: Judge) -> None:
    script = """
pip install --quiet pytest
printf 'import needed\\ndef test_docker(): assert not "installed here"\\n' > test_hidden.py
PYTHONPATH=. pytest test_hidden.py
"""

    result = judge([("Test", script)], "needed.py", log="ERROR test_hidden.py - ModuleNotFound")

    assert result.verdict.rejections == []
    assert result.checks[0].tests == {"test_hidden::test_docker": TestCounts(ran=1, failed=1)}


@pytest.mark.parametrize("offline", [3, 4], ids=["while checking the job", "in the test suite"])
def test_lost_connection_does_not_count_against_the_patch(judge: Judge, offline: int) -> None:
    """The first two sandboxes show how everything went before the patch."""
    steps = [("Install", "test ! -e ~/offline"), ("Find", "test -e found.txt")]
    suite = "test ! -e ~/offline; pip install --quiet . pytest; pytest --quiet"

    result = judge(steps, "found.txt", suite=suite, offline=offline)

    assert result.verdict.rejections == []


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
    log = "error: found.txt is missing"

    result = judge([("Check", NEEDS_FILE_AND_DOCKER)], created, excuse=excuse, log=log)

    rejected = [Rejection(rule=Rule.NOT_FIXED, detail="ci: Check")]
    assert result.verdict.rejections == ([] if accepted else rejected)
    assert result.still_failing == ["ci: Check"], "a person has to hear about it"


@pytest.mark.parametrize("excuse", ["", "There is no internet access here."])
def test_named_test_may_fail_for_a_new_reason_that_the_agent_explains(
    judge: Judge, excuse: str
) -> None:
    script = """
pip install --quiet pytest
cat > test_it.py <<'END'
from pathlib import Path
def test_it():
    if not Path("found.txt").exists():
        raise ValueError("no file")
    raise OSError("no internet")
END
pytest test_it.py
"""
    log = "FAILED test_it.py::test_it - ValueError: no file"

    result = judge([("Test", script)], "found.txt", excuse=excuse, log=log)

    assert bool(result.verdict.rejections) is not bool(excuse)


def test_error_that_ci_never_reported_does_not_have_to_go_away(judge: Judge) -> None:
    log = "error: found.txt is missing"

    result = judge([("Check", NEEDS_DOCKER_FIRST)], "found.txt", excuse="No Docker.", log=log)

    assert result.verdict.rejections == []
