"""Checks the package index that workflows of benchmark 1 expect."""

import pytest
from docker import DockerClient

from redtogreen.benchmark.dated_index import SandboxesWithDatedIndex
from redtogreen.sandbox import DockerSandboxes
from tests.helpers import sources_of

pytestmark = pytest.mark.docker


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
