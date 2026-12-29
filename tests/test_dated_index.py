"""Checks the package index that workflows of benchmark 1 expect."""

import pytest
from docker import DockerClient

from redtogreen.benchmark.dated_index import SandboxesWithDatedIndex, with_index_ready
from redtogreen.github.workflow import parse_workflow
from redtogreen.sandbox import DockerSandboxes
from tests.helpers import sources_of

STARTED_WITH_DOCKER = """
jobs:
  test:
    steps:
    - {id: wayback, run: docker run pypi-wayback}
    - {if: steps.wayback.outputs.ready == 'true', run: pip install --index-url dated .}
    - if: steps.wayback.outputs.ready != 'true' || steps.install_wayback.outcome == 'failure'
      run: pip install .
"""


def test_workflow_that_starts_the_index_itself_finds_it_ready() -> None:
    job = parse_workflow(with_index_ready(STARTED_WITH_DOCKER)).runnable("test", {})

    assert [step.command for step in job.steps[1:]] == ["pip install --index-url dated ."]


@pytest.mark.docker
@pytest.mark.parametrize("python", ["3.8", "3.12"])
def test_only_packages_of_that_day_are_installed(docker_client: DockerClient, python: str) -> None:
    sandboxes = SandboxesWithDatedIndex(DockerSandboxes(docker_client))
    with sandboxes.open(sources_of({"README.md": "hello"}), python=python) as sandbox:
        installed = sandbox.run(
            "pip install --quiet --index-url http://localhost:8629/2023-10-29 six; pip show six"
        )
        unknown = sandbox.run("pip download --index-url http://localhost:8629/2001-01-01 six")

    assert "Version: 1.16.0" in installed.output
    assert not unknown.passed
