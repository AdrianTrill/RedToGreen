"""Packages are downloaded once per run, but an agent can't change what later sandboxes get."""

from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.sandbox import open_sandbox
from redtogreen.sandbox.models import Sources
from tests.helpers import sources_of

pytestmark = pytest.mark.docker


def test_next_sandbox_starts_with_the_packages(docker_client: DockerClient, tmp_path: Path) -> None:
    project = sources_of({"README.md": "hello"})
    sources = Sources(files=project.files, downloads=tmp_path / "downloads.tar")
    without_network = "uv pip install --quiet --offline six"

    with open_sandbox(docker_client, sources) as sandbox:
        assert not sandbox.run(without_network).passed
        assert sandbox.run("uv pip install --quiet six").passed
        sandbox.keep_downloads(tmp_path / "downloads.tar")
    with open_sandbox(docker_client, sources) as sandbox:
        assert sandbox.run(without_network).passed


def test_a_run_without_downloads_is_fine(docker_client: DockerClient, tmp_path: Path) -> None:
    with open_sandbox(docker_client, sources_of({"README.md": "hello"})) as sandbox:
        sandbox.run("rm -rf ~/.cache")
        sandbox.keep_downloads(tmp_path / "downloads.tar")

    assert list(tmp_path.iterdir()) == []
