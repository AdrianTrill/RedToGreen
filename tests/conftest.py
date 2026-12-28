import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import docker
import psycopg
import pytest
from docker import DockerClient

from redtogreen.benchmark.ci_cases import Case
from redtogreen.github.app import App
from redtogreen.github.store import connect_pool
from tests.app_parts import WatchedStore
from tests.fake_github import REPOSITORY, FakeGitHub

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


@pytest.fixture(scope="session")
def database(docker_client: DockerClient) -> Iterator[str]:
    container = docker_client.containers.run(
        "postgres:18-alpine",
        detach=True,
        auto_remove=True,
        environment={"POSTGRES_PASSWORD": "test"},
        ports={"5432/tcp": ("127.0.0.1", 0)},
        tmpfs={"/var/lib/postgresql": ""},
    )
    try:
        container.reload()
        ports = container.ports["5432/tcp"]
        assert ports
        port = ports[0]["HostPort"]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        for _ in range(100):
            try:
                psycopg.connect(url, connect_timeout=1).close()
                break
            except psycopg.OperationalError:
                time.sleep(0.2)
        yield url
    finally:
        container.kill()


@pytest.fixture
def store(database: str) -> Iterator[WatchedStore]:
    with connect_pool(database) as pool:
        store = WatchedStore(pool)
        store.set_up()
        with pool.connection() as connection:
            connection.execute("TRUNCATE runs, deliveries")
            connection.execute("DROP TABLE IF EXISTS checkpoints, checkpoint_blobs")
            connection.execute("DROP TABLE IF EXISTS checkpoint_writes, checkpoint_migrations")
        yield store


@pytest.fixture
def github(demo_repo: Path, tmp_path: Path) -> FakeGitHub:
    repository = tmp_path / "remote" / f"{REPOSITORY}.git"
    subprocess.run(["git", "clone", "-q", "--bare", demo_repo, repository], check=True)
    return FakeGitHub(repository)


@pytest.fixture(scope="session")
def key() -> str:
    create = ["openssl", "genrsa", "2048"]
    return subprocess.run(create, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def app(github: FakeGitHub, key: str) -> Iterator[App]:
    with github.serve() as address:
        yield App(1, key, base_url=address)
