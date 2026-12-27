"""Proves that code in the sandbox finds no secrets and no way out."""

import socket
import threading
from collections.abc import Iterator
from ipaddress import ip_network

import pytest
from docker import DockerClient

from redtogreen.sandbox import DockerSandbox, open_sandbox
from redtogreen.sandbox.container import ENVIRONMENT
from redtogreen.sandbox.images import python_image
from tests.helpers import sources_of

pytestmark = pytest.mark.docker

BLOCKED_BY_PROXY = [
    "https://example.com",
    "https://github.com",
    "https://upload.pypi.org/legacy/",
    "https://test.pypi.org",
    "https://pypi.org:8443",
    "http://pypi.org",
    "https://1.1.1.1",
    "http://169.254.169.254/latest/meta-data/",
]


@pytest.fixture(scope="module")
def sandbox(docker_client: DockerClient) -> Iterator[DockerSandbox]:
    with open_sandbox(docker_client, sources_of({"README.md": "hello"})) as sandbox:
        yield sandbox


@pytest.fixture
def host_port() -> Iterator[int]:
    """A service on the host that accepts connections on every network interface."""
    with socket.create_server(("0.0.0.0", 0)) as server:
        threading.Thread(target=_accept_forever, args=(server,), daemon=True).start()
        yield server.getsockname()[1]


def _accept_forever(server: socket.socket) -> None:
    while True:
        try:
            server.accept()[0].close()
        except OSError:
            return


def test_code_runs_without_privileges(sandbox: DockerSandbox) -> None:
    status = sandbox.run("grep -E '^(Uid|CapEff|CapBnd|NoNewPrivs)' /proc/self/status").output

    assert dict(line.split(":\t") for line in status.splitlines()) == {
        "Uid": "1001\t1001\t1001\t1001",
        "CapEff": "0000000000000000",
        "CapBnd": "0000000000000000",
        "NoNewPrivs": "1",
    }


def test_nothing_from_the_host_is_mounted(sandbox: DockerSandbox) -> None:
    assert sandbox.container.attrs["Mounts"] == []
    assert sandbox.run("find / -name 'docker*.sock' 2>/dev/null || true").output == ""


def test_environment_holds_only_known_variables(sandbox: DockerSandbox) -> None:
    names = {line.split("=")[0] for line in sandbox.run("env").output.splitlines()}

    from_base_image = {"GPG_KEY", "LANG", "PYTHON_SHA256", "PYTHON_VERSION", "VIRTUAL_ENV"}
    from_shell = {"HOME", "HOSTNAME", "PATH", "PWD", "SHLVL", "_"}
    assert names <= from_base_image | from_shell | set(ENVIRONMENT)


def test_host_secrets_do_not_leak(
    docker_client: DockerClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = "canary-5f1d7c9e"
    for name in ("GITHUB_TOKEN", "LLM_API_KEY", "GITHUB_APP_PRIVATE_KEY"):
        monkeypatch.setenv(name, secret)

    with open_sandbox(docker_client, sources_of({"README.md": "hello"})) as sandbox:
        environments = sandbox.run("cat /proc/[0-9]*/environ 2>/dev/null || true").output
        files = sandbox.run(
            f"grep -rl --exclude-dir=proc --exclude-dir=sys {secret} / 2>/dev/null || true"
        ).output

    assert "HTTPS_PROXY" in environments
    assert secret not in environments
    assert files == ""


def test_packages_can_be_installed(sandbox: DockerSandbox) -> None:
    assert sandbox.run("pip install --quiet six && python -c 'import six'").passed


def test_code_can_reach_its_own_server(sandbox: DockerSandbox) -> None:
    sandbox.run("python -m http.server 8001 >/dev/null 2>&1 & sleep 1")

    assert sandbox.run("curl -s -m 3 http://localhost:8001/README.md").output == "hello"


@pytest.mark.parametrize("url", BLOCKED_BY_PROXY)
def test_proxy_refuses_everything_but_the_registry(sandbox: DockerSandbox, url: str) -> None:
    status = "%{http_connect} %{http_code}"
    reply = sandbox.run(f"curl -s -m 10 -o /dev/null -w '{status}' {url} || true").output

    assert "403" in reply


@pytest.mark.parametrize("target", ["https://1.1.1.1", "https://pypi.org"])
def test_nothing_is_reachable_without_the_proxy(sandbox: DockerSandbox, target: str) -> None:
    assert not sandbox.run(f"curl -s -m 5 --noproxy '*' {target}").passed


def test_outside_names_do_not_resolve(sandbox: DockerSandbox) -> None:
    """Name lookups can smuggle data out, even when connections are blocked."""
    assert sandbox.run("getent hosts proxy").passed
    assert not sandbox.run("getent hosts example.com").passed


def test_the_docker_host_is_unreachable(
    docker_client: DockerClient, sandbox: DockerSandbox, host_port: int
) -> None:
    connect = f"</dev/tcp/host.docker.internal/{host_port}"
    ordinary_container = docker_client.containers.run(
        python_image(docker_client, "3.12"),
        ["bash", "-c", f"{connect} && echo reached"],
        extra_hosts={"host.docker.internal": "host-gateway"},
        remove=True,
    )
    assert ordinary_container == b"reached\n"

    (network_name,) = sandbox.container.attrs["NetworkSettings"]["Networks"]
    (addresses,) = docker_client.networks.get(network_name).attrs["IPAM"]["Config"]
    assert "Gateway" not in addresses, "the host has an address on the sandbox's network"
    first_address = str(next(ip_network(addresses["Subnet"]).hosts()))
    for host in (first_address, "host.docker.internal", "172.17.0.1", "192.168.65.254"):
        assert not sandbox.run(f"timeout 3 bash -c '</dev/tcp/{host}/{host_port}'").passed


def test_sandboxes_cannot_reach_each_other(
    docker_client: DockerClient, sandbox: DockerSandbox
) -> None:
    with open_sandbox(docker_client, sources_of({"README.md": "hello"})) as other:
        address = other.run("hostname -i").output.strip()
        other.run("python -m http.server 8000 >/dev/null 2>&1 & sleep 1")
        fetch = f"curl -s -m 3 --noproxy '*' http://{address}:8000/README.md"

        assert other.run(fetch).output == "hello"
        assert not sandbox.run(fetch).passed
