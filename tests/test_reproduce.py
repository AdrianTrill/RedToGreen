"""Checks how a failed step is repeated."""

import pytest
from docker import DockerClient

from redtogreen.flow.reproduce import Behavior, reproduce
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.sandbox import DockerSandboxes, Limits
from tests.helpers import sources_of

pytestmark = pytest.mark.docker

FORMAT = """
before=$(cat app.py)
sed -i s/one/two/ app.py
[ "$before" = "$(cat app.py)" ]
"""


def test_tool_that_repairs_what_it_finds_does_not_look_flaky(docker_client: DockerClient) -> None:
    setup = RunnableStep(number=0, label="Setup", command="echo three >> app.py")
    failed = RunnableStep(number=1, label="Format", command=FORMAT)
    later = RunnableStep(number=2, label="Show", command="cat app.py")
    job = RunnableJob(
        id="lint", name="lint", python="3.12", runner="ubuntu-latest", steps=[setup, failed, later]
    )

    result = reproduce(DockerSandboxes(docker_client), sources_of({"app.py": "one\n"}), job, failed)

    assert result.behavior is Behavior.FAILS
    assert result.later[0].result.output == "one\nthree\n", "it starts with what the setup left"


def test_steps_that_never_finish_are_known(docker_client: DockerClient) -> None:
    slow = RunnableStep(number=0, label="Tests", command="sleep 60")
    failed = RunnableStep(number=1, label="Lint", command="exit 1")
    job = RunnableJob(
        id="ci", name="ci", python="3.12", runner="ubuntu-latest", steps=[slow, failed]
    )

    result = reproduce(
        DockerSandboxes(docker_client),
        sources_of({"app.py": ""}),
        job,
        failed,
        limits=Limits(command_seconds=1),
    )

    assert result.behavior is Behavior.FAILS
    assert result.too_slow == {slow.number}
