import subprocess
from pathlib import Path

import docker
import pytest

from redtogreen.benchmark.ci_cases import Case

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def docker_client() -> docker.DockerClient:
    return docker.from_env()


@pytest.fixture(scope="session")
def demo_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The demo repository: a healthy main branch, and one branch per planted failure."""
    folder = tmp_path_factory.mktemp("demo") / "repo"
    subprocess.run([ROOT / "demo" / "build.sh", folder], check=True)
    return folder


@pytest.fixture
def patient(monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow enough attempts to be sure of seeing the demo's flaky test both pass and fail.

    With the usual ten, it looks steady once in 500 times, and then this test suite is flaky too.
    """
    monkeypatch.setattr("redtogreen.flow.reproduce.MAX_ATTEMPTS", 50)


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch, demo_repo: Path) -> None:
    monkeypatch.setattr(Case, "url", str(demo_repo))
