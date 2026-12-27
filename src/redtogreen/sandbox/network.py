"""Network access for sandboxes: a private network each, with one filtering proxy as the way out."""

import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from docker import DockerClient
from docker.errors import APIError, NotFound
from docker.models.containers import Container
from docker.models.networks import Network

from redtogreen.sandbox.images import proxy_image

LABEL = "redtogreen"
PROXY_NAME = "redtogreen-proxy"
PROXY_URL = "http://proxy:3128"
PROXY_VARIABLES = {
    **dict.fromkeys(["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"], PROXY_URL),
    # Tests often start a server of their own, which the proxy can't reach.
    **dict.fromkeys(["NO_PROXY", "no_proxy"], "localhost,127.0.0.1,::1"),
}
PROXY_START_SECONDS = 15
STARTUP_TIME = timedelta(minutes=2)


@contextmanager
def private_network(client: DockerClient) -> Iterator[Network]:
    """Create a network that holds one sandbox and the proxy, and nothing else.

    "internal" removes the route to the internet. "isolated" also removes the host's own address,
    so the sandbox can't reach services on the machine that runs Docker.
    """
    remove_leftovers(client)
    proxy = ensure_proxy(client)
    network = client.networks.create(
        f"{LABEL}-{uuid4().hex[:12]}",
        driver="bridge",
        internal=True,
        options={"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
        labels={LABEL: "sandbox"},
    )
    try:
        network.connect(proxy, aliases=["proxy"])
        yield network
    finally:
        _remove(network)


@contextmanager
def behind_proxy(client: DockerClient, container: Container) -> Iterator[None]:
    """Move a container that somebody else started to a private network, and back at the end."""
    container.reload()
    usual = container.attrs["NetworkSettings"]["Networks"]
    with private_network(client) as network:
        for name in usual:
            client.networks.get(name).disconnect(container)
        network.connect(container)
        try:
            yield
        finally:
            network.disconnect(container)
            for name, settings in usual.items():
                client.networks.get(name).connect(container, aliases=settings["Aliases"])


def remove_leftovers(client: DockerClient, older_than: timedelta = STARTUP_TIME) -> None:
    """Delete networks that a crash left behind: old enough to be in use, but without a sandbox."""
    for network in client.networks.list(filters={"label": LABEL}):
        with suppress(NotFound):
            network.reload()
            age = datetime.now(UTC) - datetime.fromisoformat(network.attrs["Created"])
            members = {member["Name"] for member in network.attrs["Containers"].values()}
            if age >= older_than and members <= {PROXY_NAME}:
                _remove(network)


def ensure_proxy(client: DockerClient) -> Container:
    """Return the running proxy, replacing one that was started from an older configuration."""
    tag = proxy_image(client)
    existing = _find_proxy(client)
    if existing:
        if existing.status == "running" and existing.image and tag in existing.image.tags:
            return existing
        existing.remove(force=True)
    try:
        proxy = client.containers.run(
            tag,
            name=PROXY_NAME,
            detach=True,
            labels={LABEL: "proxy"},
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            mem_limit="256m",
            pids_limit=64,
            use_config_proxy=False,
        )
    except APIError as error:
        # Another process started the proxy between our check and our attempt.
        if error.status_code != 409:
            raise
        proxy = client.containers.get(PROXY_NAME)
    _wait_until_listening(proxy)
    return proxy


def _find_proxy(client: DockerClient) -> Container | None:
    try:
        return client.containers.get(PROXY_NAME)
    except NotFound:
        return None


def _wait_until_listening(proxy: Container) -> None:
    deadline = time.monotonic() + PROXY_START_SECONDS
    while time.monotonic() < deadline:
        if proxy.exec_run(["bash", "-c", "</dev/tcp/127.0.0.1/3128"]).exit_code == 0:
            return
        time.sleep(0.2)
    raise RuntimeError(f"The sandbox proxy did not start: {proxy.logs(tail=20).decode()}")


def _remove(network: Network) -> None:
    """Another process may be cleaning up at the same moment, so parts of it can be gone."""
    with suppress(APIError):
        network.disconnect(PROXY_NAME, force=True)
    with suppress(NotFound):
        network.remove()
