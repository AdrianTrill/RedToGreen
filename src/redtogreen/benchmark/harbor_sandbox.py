"""Lets the flow work in a container that Harbor has prepared.

Harbor gives every task one container, where the project is already installed. So a "new sandbox"
is the same container with the project's files set back to where they should be. What the
installation created, such as compiled modules, stays in place because git ignores it.
"""

import asyncio
import shlex
import tempfile
from collections.abc import Coroutine, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from harbor.environments.base import BaseEnvironment

from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import CommandResult, Limits, Sources

SCRATCH = "/tmp/redtogreen"
GRACE_SECONDS = 30
KILLED = 137
FIND_PROJECT = (
    'for folder in "$PWD" /testbed /app /workspace /repo; do '
    '[ -d "$folder/.git" ] && echo "$folder" && exit; done; exit 1'
)


class HarborSandbox:
    scratch = SCRATCH

    def __init__(
        self, environment: BaseEnvironment, loop: asyncio.AbstractEventLoop, limits: Limits
    ) -> None:
        self._environment = environment
        self._loop = loop
        self._limits = limits
        self.workspace = ""
        self.workspace = self.run(f"mkdir -p {SCRATCH}; {FIND_PROJECT}").output.strip()

    def run(
        self,
        command: str,
        *,
        seconds: float | None = None,
        env: Mapping[str, str] | None = None,
        folder: str = "",
    ) -> CommandResult:
        limit = min(seconds or self._limits.command_seconds, self._limits.command_seconds)
        started = self._loop.time()
        script = f"timeout --signal=KILL {limit:.0f} bash -e -c {shlex.quote(command)} 2>&1"
        try:
            result = self._wait_for(
                self._environment.exec(
                    script,
                    cwd=f"{self.workspace}/{folder}" if self.workspace else None,
                    env=dict(env or {}),
                    timeout_sec=int(limit) + GRACE_SECONDS,
                )
            )
            output, exit_code = result.stdout or "", result.return_code
        except TimeoutError:
            output, exit_code = "", KILLED
        elapsed = self._loop.time() - started
        return CommandResult(
            command=command,
            exit_code=exit_code,
            output=output[-self._limits.output_bytes :],
            seconds=round(elapsed, 2),
            timed_out=elapsed >= limit,
        )

    def upload(self, path: str, content: bytes) -> CommandResult:
        with tempfile.NamedTemporaryFile() as file:
            file.write(content)
            file.flush()
            self._wait_for(self._environment.upload_file(file.name, f"{SCRATCH}/incoming"))
        target = shlex.quote(path)
        return self.run(f"mkdir -p $(dirname {target}); cp {SCRATCH}/incoming {target}")

    def download(self, path: str) -> bytes | None:
        source = shlex.quote(path)
        if not self.run(f"[ -f {source} ] && [ ! -L {source} ]").passed:
            return None
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "file"
            self._wait_for(self._environment.download_file(path, target))
            return target.read_bytes()

    def _wait_for[T](self, call: Coroutine[Any, Any, T]) -> T:
        """Harbor is asynchronous and the flow is not, so it runs in a thread of its own."""
        return asyncio.run_coroutine_threadsafe(call, self._loop).result()


class HarborSandboxes:
    def __init__(self, environment: BaseEnvironment, loop: asyncio.AbstractEventLoop) -> None:
        self._environment = environment
        self._loop = loop
        first = HarborSandbox(environment, loop, Limits())
        self._start = first.run("git rev-parse HEAD").output.strip()

    def copy_project(self, folder: Path) -> GitRepo:
        """Copy the project as it is now to the host, without its history."""
        sandbox = HarborSandbox(self._environment, self._loop, Limits())
        tree = sandbox.run("git rev-parse HEAD^{tree}").output.strip()
        packed = sandbox.run(
            f"echo 'HEAD^{{tree}}' | git pack-objects --revs --stdout -q > {SCRATCH}/project.pack"
        )
        pack = sandbox.download(f"{SCRATCH}/project.pack")
        if not packed.passed or pack is None:
            raise RuntimeError(f"The project can't be read: {packed.output}")
        return GitRepo.from_pack(folder, pack, tree)

    @contextmanager
    def open(
        self, sources: Sources, *, python: str = "3.12", limits: Limits | None = None
    ) -> Iterator[HarborSandbox]:
        sandbox = HarborSandbox(self._environment, self._loop, limits or Limits())
        self._fill(sandbox, sources)
        yield sandbox

    def leave_behind(self, sources: Sources) -> None:
        """End with these files in place, on top of the commit that the task started with."""
        sandbox = HarborSandbox(self._environment, self._loop, Limits())
        self._fill(sandbox, sources)
        sandbox.run(f"git reset --quiet {self._start}")

    def _fill(self, sandbox: HarborSandbox, sources: Sources) -> None:
        archive = f"{SCRATCH}/project.tar"
        sandbox.upload(archive, sources.files)
        filled = sandbox.run(
            "git config user.name redtogreen; git config user.email redtogreen@localhost;"
            f"git reset --quiet --hard {self._start}; git clean --quiet -fd;"
            f"git ls-files -z | xargs -0 rm -f; tar -xf {archive};"
            f"git add --update; tar -tf {archive} | grep -v '/$' | git add --force "
            "--pathspec-from-file=-; git commit --quiet --allow-empty --no-verify --message=start"
        )
        if not filled.passed:
            raise RuntimeError(f"Could not set the project back: {filled.output[-1_000:]}")
