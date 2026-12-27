"""Steps hand values to later steps through files, as on GitHub's machines."""

import pytest
from docker import DockerClient

from redtogreen.sandbox import open_sandbox
from tests.helpers import sources_of

pytestmark = pytest.mark.docker


def test_later_steps_see_what_earlier_ones_left(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, sources_of({"tools/greet": "echo hello"})) as sandbox:
        first = sandbox.run(
            'echo "NAME=a value with = and spaces" >> $GITHUB_ENV\n'
            'printf "LINES<<END\\none\\ntwo\\nEND\\nLAST=x" >> $GITHUB_ENV\n'
            'echo "$PWD/tools" >> $GITHUB_PATH; chmod +x tools/greet\n'
            "echo result=1 >> $GITHUB_OUTPUT; echo done >> $GITHUB_STEP_SUMMARY\n"
        )
        second = sandbox.run('echo "$NAME|$LINES|$LAST"; greet')

    assert first.passed, first.output
    assert second.output == "a value with = and spaces|one\ntwo|x\nhello\n"


def test_branch_is_not_one_that_hooks_protect(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, sources_of({"README.md": "hello"})) as sandbox:
        assert sandbox.run("git branch --show-current").output not in {"main\n", "master\n"}
