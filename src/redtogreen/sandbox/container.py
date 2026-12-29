"""One throwaway container for running untrusted code."""

import io
import shlex
import tarfile
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from typing import BinaryIO

from docker import DockerClient
from docker.errors import APIError
from docker.models.containers import Container

from redtogreen.sandbox.images import python_image
from redtogreen.sandbox.models import CommandResult, Limits, Sources
from redtogreen.sandbox.network import LABEL, PROXY_VARIABLES, private_network

HOME = "/home/runner"
WORKSPACE = "/workspace"
COPIES = f"{HOME}/github"
CACHE = f"{HOME}/.cache"
MAX_KEPT_MB = 3_000
USER_ID = 1001
KILLED = 137
GRACE_SECONDS = 5
STOP_SECONDS = 30
MAX_DOWNLOAD_BYTES = 20_000_000

# The complete environment besides PATH and HOME. Nothing is copied from the host.
ENVIRONMENT = {
    "BASH_ENV": "/opt/runner-files.sh",
    "CI": "true",
    "GITHUB_ACTIONS": "true",
    "GITHUB_ENV": f"{HOME}/ci/env",
    "GITHUB_EVENT_NAME": "push",
    "GITHUB_OUTPUT": f"{HOME}/ci/output",
    "GITHUB_PATH": f"{HOME}/ci/path",
    "GITHUB_STEP_SUMMARY": f"{HOME}/ci/summary",
    "GITHUB_WORKSPACE": WORKSPACE,
    "RUNNER_OS": "Linux",
    "RUNNER_TEMP": "/tmp",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "PYTHONUNBUFFERED": "1",
    **PROXY_VARIABLES,
}


FROM_INDEX = r"""
find / -xdev -name '*.dist-info' -type d ! -path '/usr/*' 2>/dev/null | while read -r folder; do
    [ -e "$folder/direct_url.json" ] || basename "$folder" .dist-info
done
"""

downloaded_packages: ContextVar[set[str] | None] = ContextVar("downloaded_packages", default=None)
"""If a set is stored here, it collects the packages that sandboxes got from the registry.

The benchmarks use this to notice when a project downloads itself in a later, fixed version.
"""


class SandboxStoppedError(Exception):
    """The container is gone."""

    def __init__(self) -> None:
        super().__init__("The sandbox ended, because it used up its time or broke a limit.")


@contextmanager
def _while_it_runs() -> Iterator[None]:
    """A container can end at any moment. Then Docker answers the next request with an error."""
    try:
        yield
    except APIError as error:
        raise SandboxStoppedError from error


class DockerSandbox:
    workspace = WORKSPACE
    scratch = HOME

    def __init__(self, client: DockerClient, container: Container, limits: Limits) -> None:
        self._api = client.api
        self._container = container
        self._limits = limits

    @property
    def container(self) -> Container:
        return self._container

    def run(
        self,
        command: str,
        *,
        seconds: float | None = None,
        env: Mapping[str, str] | None = None,
        folder: str = "",
    ) -> CommandResult:
        """Run a command with `bash -e`, as GitHub does, and return its result.

        `timeout` ends a slow command but keeps the container usable. Untrusted code could kill
        `timeout` itself, so a timer on the host stops the whole container if that happens.
        """
        limit = min(seconds or self._limits.command_seconds, self._limits.command_seconds)
        with _while_it_runs():
            execution = self._api.exec_create(
                self._container.id,
                ["timeout", "--signal=KILL", str(limit), "bash", "-e", "-c", command],
                environment=dict(env or {}),
                workdir=f"{WORKSPACE}/{folder}",
            )["Id"]
        watchdog = threading.Timer(limit + GRACE_SECONDS, self.stop)
        started = time.monotonic()
        watchdog.start()
        try:
            with _while_it_runs():
                chunks = self._api.exec_start(execution, stream=True)
                output = _tail(chunks, self._limits.output_bytes)
        finally:
            watchdog.cancel()
            watchdog.join()
        elapsed = time.monotonic() - started
        return CommandResult(
            command=command,
            exit_code=self._exit_code(execution),
            output=output,
            seconds=round(elapsed, 2),
            timed_out=elapsed >= limit,
        )

    def copy_in(self, archive: bytes | BinaryIO) -> None:
        """Unpack an archive in the home folder."""
        with _while_it_runs():
            self._container.put_archive(HOME, archive)

    def upload(self, path: str, content: bytes) -> CommandResult:
        """Write a file as the sandbox user, so its normal permissions apply."""
        self.copy_in(_tar_with("incoming", content))
        target = shlex.quote(path)
        return self.run(f"mkdir -p $(dirname {target}); cp {HOME}/incoming {target}")

    def download(self, path: str) -> bytes | None:
        """Read a file, or return None if it is missing, too large or not a regular file."""
        try:
            chunks, info = self._container.get_archive(path)
        except APIError as error:
            if error.is_client_error():
                return None
            raise SandboxStoppedError from error
        if info is None or info["size"] > MAX_DOWNLOAD_BYTES:
            return None
        with tarfile.open(fileobj=io.BytesIO(b"".join(chunks))) as archive:
            entry = archive.next()
            file = archive.extractfile(entry) if entry and entry.isfile() else None
            return file.read() if file else None

    def keep_downloads(self, file: Path) -> None:
        megabytes = self.run(f"du -sm {CACHE} | cut -f1").output.strip()
        if not megabytes.isdigit() or int(megabytes) > MAX_KEPT_MB:
            return
        unfinished = file.with_suffix(".part")
        with unfinished.open("wb") as target, _while_it_runs():
            target.writelines(self._container.get_archive(CACHE)[0])
        unfinished.replace(file)

    @property
    def is_running(self) -> bool:
        try:
            self._container.reload()
        except APIError:
            return False
        return bool(self._container.status == "running")

    def stop(self) -> None:
        """Destroy the container and wait until it is gone. Until then it still accepts commands."""
        with suppress(APIError):
            self._container.kill()
        with suppress(APIError):
            self._container.wait(condition="removed", timeout=STOP_SECONDS)

    def _exit_code(self, execution: str) -> int:
        """Return the exit code, or KILLED if the container ended before the command did."""
        try:
            code: int | None = self._api.exec_inspect(execution)["ExitCode"]
        except APIError:
            return KILLED
        return KILLED if code is None else code


class DockerSandboxes:
    def __init__(self, client: DockerClient) -> None:
        self._client = client

    def open(
        self, sources: Sources, *, python: str = "3.12", limits: Limits | None = None
    ) -> AbstractContextManager[DockerSandbox]:
        return open_sandbox(self._client, sources, python=python, limits=limits)


@contextmanager
def open_sandbox(
    client: DockerClient,
    sources: Sources,
    *,
    python: str = "3.12",
    limits: Limits | None = None,
) -> Iterator[DockerSandbox]:
    """Start a container holding a project, and destroy it afterwards.

    No folder or socket from the host is mounted: files are copied in instead.
    """
    limits = limits or Limits()
    image = python_image(client, python)
    with private_network(client) as network:
        container = client.containers.run(
            image,
            # If this process crashes, the container still ends on its own.
            ["sleep", str(limits.lifetime_seconds)],
            detach=True,
            auto_remove=True,
            init=True,
            user=str(USER_ID),
            environment={**ENVIRONMENT, **sources.env},
            network=network.name,
            labels={LABEL: "sandbox"},
            mem_limit=f"{limits.memory_mb}m",
            memswap_limit=f"{limits.memory_mb}m",
            nano_cpus=int(limits.cpus * 1e9),
            pids_limit=limits.processes,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            use_config_proxy=False,
        )
        sandbox = DockerSandbox(client, container, limits)
        try:
            _unpack(sandbox, sources)
            yield sandbox
            _note_downloads(sandbox)
        finally:
            sandbox.stop()


def _unpack(sandbox: DockerSandbox, sources: Sources) -> None:
    """Copy everything in and unpack it as the sandbox user, who then owns the files.

    The project becomes a git repository with one commit, because CI and many tools expect one.
    Its branch isn't called main, because some hooks refuse to run there.
    """
    script = (
        "git config --global user.name runner; git config --global user.email runner@localhost;"
        f"tar -xf {HOME}/project.tar -C {WORKSPACE}; rm {HOME}/project.tar;"
        "git init --quiet --initial-branch=sandbox; git add --all --force;"
        "git commit --quiet --allow-empty --message=snapshot;"
    )
    if sources.downloads and sources.downloads.exists():
        with sources.downloads.open("rb") as archive:
            sandbox.copy_in(archive)
    sandbox.copy_in(_tar_with("project.tar", sources.files))
    if sources.github_copies:
        sandbox.copy_in(_tar_with("copies.tar", sources.github_copies))
        script += (
            f"mkdir {COPIES}; tar -xf {HOME}/copies.tar -C {COPIES}; rm {HOME}/copies.tar;"
            f"git config --global url.{COPIES}/.insteadOf https://github.com/"
        )
    unpacked = sandbox.run(script)
    if unpacked.timed_out or not sandbox.is_running:
        raise SandboxStoppedError
    if not unpacked.passed:
        raise RuntimeError(f"Could not fill the sandbox: {unpacked.output}")


def _note_downloads(sandbox: DockerSandbox) -> None:
    """List installed packages that didn't come from a local folder, as "name-version"."""
    downloads = downloaded_packages.get()
    if downloads is not None:
        with suppress(SandboxStoppedError):
            downloads.update(sandbox.run(FROM_INDEX).output.split())


def _tar_with(name: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        entry = tarfile.TarInfo(name)
        entry.size = len(content)
        entry.uid = entry.gid = USER_ID
        archive.addfile(entry, io.BytesIO(content))
    return buffer.getvalue()


def _tail(chunks: Iterable[bytes], limit: int) -> str:
    """Keep only the end, where failures are reported, so endless output can't fill memory."""
    kept = bytearray()
    for chunk in chunks:
        kept += chunk
        if len(kept) > 2 * limit:
            del kept[:-limit]
    return bytes(kept[-limit:]).decode(errors="replace")
