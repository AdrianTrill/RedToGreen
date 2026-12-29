"""Checks that a sandbox can't use more than its share, even when code tries to."""

import time
from datetime import timedelta
from unittest.mock import DEFAULT, patch

import pytest
from docker import DockerClient

from redtogreen.sandbox import Limits, SandboxStoppedError, open_sandbox
from redtogreen.sandbox.network import LABEL, PROXY_NAME, remove_leftovers
from tests.helpers import sources_of

pytestmark = pytest.mark.docker

PROJECT = sources_of({"README.md": "hello"})


def test_memory_cpu_and_processes_are_limited(docker_client: DockerClient) -> None:
    limits = Limits(memory_mb=256, cpus=0.5, processes=64)

    with open_sandbox(docker_client, PROJECT, limits=limits) as sandbox:
        settings = sandbox.run(
            "cd /sys/fs/cgroup && cat memory.max memory.swap.max cpu.max pids.max"
        )
        too_much_memory = sandbox.run("python -c 'bytearray(600 * 1024 * 1024)'")
        still_usable = sandbox.run("echo yes")

    assert settings.output.split() == [str(256 * 1024 * 1024), "0", "50000", "100000", "64"]
    assert not too_much_memory.passed
    assert still_usable.passed


def test_slow_command_is_stopped_and_the_sandbox_stays_usable(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, PROJECT) as sandbox:
        slow = sandbox.run("sleep 60", seconds=1)
        next_command = sandbox.run("echo next")

    assert slow.timed_out
    assert not slow.passed
    assert next_command.output == "next\n"


def test_code_cannot_escape_the_time_limit(docker_client: DockerClient) -> None:
    """Code can freeze the timer inside the container, but not the one on the host."""
    with open_sandbox(docker_client, PROJECT) as sandbox:
        started = time.monotonic()
        result = sandbox.run("kill -STOP $PPID; sleep 60", seconds=1)

        assert result.timed_out
        assert time.monotonic() - started < 20
        with pytest.raises(SandboxStoppedError):
            sandbox.run("echo still here")


def test_container_ends_on_its_own(docker_client: DockerClient) -> None:
    """A crash of RedToGreen must not leave untrusted code running."""
    with open_sandbox(docker_client, PROJECT, limits=Limits(lifetime_seconds=2)) as sandbox:
        time.sleep(4)

        with pytest.raises(SandboxStoppedError):
            sandbox.run("echo still here")


def test_container_can_end_just_before_its_command_starts(docker_client: DockerClient) -> None:
    def stop_first(*_: object, **__: object) -> object:
        sandbox.stop()
        return DEFAULT

    with (
        open_sandbox(docker_client, PROJECT) as sandbox,
        patch.object(docker_client.api, "exec_start", wraps=docker_client.api.exec_start) as start,
    ):
        start.side_effect = stop_first

        with pytest.raises(SandboxStoppedError):
            sandbox.run("echo still here")


def test_nothing_can_be_copied_into_a_container_that_is_gone(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, PROJECT) as sandbox:
        sandbox.stop()

        with pytest.raises(SandboxStoppedError):
            sandbox.upload(f"{sandbox.workspace}/new.py", b"")


def test_too_little_time_to_fill_a_sandbox_is_not_a_crash(docker_client: DockerClient) -> None:
    """This happens if a run reaches its time limit at the start of a check."""
    limits = Limits(command_seconds=0.001)

    with pytest.raises(SandboxStoppedError), open_sandbox(docker_client, PROJECT, limits=limits):
        pass


def test_networks_left_by_a_crash_are_removed(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, PROJECT):
        leftover = docker_client.networks.create("redtogreen-crashed", labels={LABEL: "sandbox"})
        leftover.connect(PROXY_NAME)
        # Another process is cleaning up too, and has already disconnected the proxy.
        half_gone = docker_client.networks.create("redtogreen-half", labels={LABEL: "sandbox"})
        in_use = _sandbox_networks(docker_client) - {leftover.name, half_gone.name}

        remove_leftovers(docker_client)
        assert leftover.name in _sandbox_networks(docker_client), "it might still be starting"

        remove_leftovers(docker_client, older_than=timedelta(0))
        assert _sandbox_networks(docker_client) == in_use


def _sandbox_networks(client: DockerClient) -> set[str | None]:
    return {network.name for network in client.networks.list(filters={"label": LABEL})}


def test_only_the_end_of_long_output_is_kept(docker_client: DockerClient) -> None:
    with open_sandbox(docker_client, PROJECT, limits=Limits(output_bytes=100)) as sandbox:
        result = sandbox.run("yes | head -c 5000000; echo; echo the end")

    assert len(result.output) == 100
    assert result.output.endswith("the end\n")
