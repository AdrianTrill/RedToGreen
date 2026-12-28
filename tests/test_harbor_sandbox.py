"""Checks that a container prepared by Harbor works like a fresh sandbox and ends with the fix."""

import asyncio
import io
import tarfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from docker import DockerClient
from docker.models.containers import Container

from redtogreen.benchmark.harbor_sandbox import HarborSandboxes
from redtogreen.sandbox.images import python_image
from redtogreen.sandbox.network import behind_proxy
from tests.helpers import sources_of

pytestmark = pytest.mark.docker

SET_UP = """
git config --global init.defaultBranch main; git config --global user.name a
git config --global user.email a@localhost
git init -q /testbed/submodule; cd /testbed/submodule; echo tool > run.sh
git add . ; git commit -qm tool
git init -q /testbed; cd /testbed; echo "*.so" > .gitignore; echo old > code.py
echo 1.0 > uv.lock; git add . ; git commit -qm original
echo built > module.so; echo 1.1 > uv.lock; echo paths > .env
"""
"""A project after its installation, which also changed a file and created unknown ones."""

FILES = {".gitignore": "*.so\n", "uv.lock": "1.0\n"}


@dataclass
class Finished:
    stdout: str
    return_code: int


class PreparedContainer:
    """Does with the Docker SDK what Harbor does for a task."""

    def __init__(self, container: Container) -> None:
        self.container = container

    async def exec(
        self,
        command: str,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_sec: int | None = None,
    ) -> Finished:
        done = self.container.exec_run(["bash", "-c", command], workdir=cwd, environment=env)
        assert isinstance(done.output, bytes)
        assert done.exit_code is not None
        return Finished(done.output.decode(), done.exit_code)

    async def upload_file(self, source_path: Path | str, target_path: str) -> None:
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w") as tar:
            tar.add(source_path, arcname=target_path)
        self.container.put_archive("/", packed.getvalue())

    async def download_file(self, source_path: str, target_path: Path | str) -> None:
        packed = io.BytesIO(b"".join(self.container.get_archive(source_path)[0]))
        with tarfile.open(fileobj=packed) as tar:
            (member,) = tar.getmembers()
            content = tar.extractfile(member)
            assert content is not None
            Path(target_path).write_bytes(content.read())


@pytest.fixture
def container(docker_client: DockerClient) -> Iterator[Container]:
    image = python_image(docker_client, "3.12")
    container = docker_client.containers.run(
        image, ["sleep", "300"], detach=True, user="root", environment={"LC_ALL": "C"}
    )
    assert container.exec_run(["bash", "-c", SET_UP]).exit_code == 0
    yield container
    container.remove(force=True)


@pytest.fixture
def sandboxes(container: Container) -> Iterator[HarborSandboxes]:
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever)
    thread.start()
    yield HarborSandboxes(PreparedContainer(container), loop)
    loop.call_soon_threadsafe(loop.stop)
    thread.join()


def test_every_sandbox_starts_from_the_given_files(sandboxes: HarborSandboxes) -> None:
    files = sources_of({**FILES, "code.py": "new\n"})
    with sandboxes.open(files) as sandbox:
        assert sandbox.run("cat code.py").output == "new\n"
        sandbox.run("echo changed > code.py; echo more > extra.py; git commit -qam mine")
    with sandboxes.open(files) as sandbox:
        assert sandbox.run("ls").output == "code.py\nmodule.so\nsubmodule\nuv.lock\n"
        assert sandbox.run("cat code.py submodule/run.sh").output == "new\ntool\n"


def test_file_names_can_contain_invisible_characters(sandboxes: HarborSandboxes) -> None:
    name = "run.sh\u200e"
    with sandboxes.open(sources_of({**FILES, name: "tool\n"})) as sandbox:
        assert sandbox.run(f"git show HEAD:{name}").output == "tool\n"


def test_what_the_installation_did_stays(sandboxes: HarborSandboxes) -> None:
    files = sources_of({**FILES, "code.py": "new\n"})
    for _ in range(2):
        with sandboxes.open(files) as sandbox:
            assert sandbox.run("cat uv.lock .env").output == "1.1\npaths\n"
            assert sandbox.run("git status --short").output == "", "it isn't the agent's work"


def test_the_fix_is_left_behind_on_the_original_commit(
    container: Container, sandboxes: HarborSandboxes
) -> None:
    with sandboxes.open(sources_of({**FILES, "code.py": "try\n"})) as sandbox:
        sandbox.run("echo rubbish > rubbish.py")
    sandboxes.leave_behind(sources_of({**FILES, "code.py": "fixed\n", "test_new.py": "new\n"}))
    look = "git log --format=%s; git status --short; cat code.py uv.lock .env"
    seen = container.exec_run(["bash", "-c", look], workdir="/testbed").output
    assert seen == b"original\n M code.py\n M uv.lock\n?? test_new.py\nfixed\n1.1\npaths\n"


def test_an_agent_has_no_internet_access(
    docker_client: DockerClient, container: Container, sandboxes: HarborSandboxes
) -> None:
    def networks() -> set[str]:
        container.reload()
        return set(container.attrs["NetworkSettings"]["Networks"])

    usual = networks()
    with behind_proxy(docker_client, container), sandboxes.open(sources_of({"a": ""})) as sandbox:
        assert networks().isdisjoint(usual)
        assert not sandbox.run("curl -sf -m 10 https://github.com").passed
        assert sandbox.run("pip download --no-deps --dest /tmp six").passed
    assert networks() == usual
