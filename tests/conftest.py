import subprocess
from pathlib import Path

import docker
import pytest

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
