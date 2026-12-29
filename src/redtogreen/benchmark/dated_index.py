"""Gives sandboxes the package index of a past day, which many workflows of benchmark 1 expect.

On GitHub, those workflows start a service container that lists only what PyPI had on a given date.
A small server inside the sandbox takes its place, for all systems alike.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from redtogreen.sandbox import Limits, Sandbox, Sandboxes, Sources

SERVER = Path(__file__).with_name("dated_index_server.py")
START = """
/usr/local/bin/python {script} >/dev/null 2>&1 &
for _ in $(seq 100); do curl -s -o /dev/null http://localhost:8629/ && exit; sleep 0.1; done
exit 1
"""
ASKS_IF_READY = re.compile(r"steps\.wayback\.outputs\.ready (==|!=) 'true'")


def with_index_ready(workflow: str) -> str:
    """Some workflows start the index with Docker, and only use it if that has worked.

    The sandbox has no Docker, but its own index is always ready.
    """
    return ASKS_IF_READY.sub(lambda asked: "true" if asked[1] == "==" else "false", workflow)


class SandboxesWithDatedIndex:
    def __init__(self, sandboxes: Sandboxes) -> None:
        self._sandboxes = sandboxes

    @contextmanager
    def open(
        self, sources: Sources, *, python: str = "3.12", limits: Limits | None = None
    ) -> Iterator[Sandbox]:
        with self._sandboxes.open(sources, python=python, limits=limits) as sandbox:
            script = f"{sandbox.scratch}/dated_index_server.py"
            sandbox.upload(script, SERVER.read_bytes())
            started = sandbox.run(START.format(script=script))
            if not started.passed:
                raise RuntimeError(f"The package index didn't start: {started.output}")
            yield sandbox
