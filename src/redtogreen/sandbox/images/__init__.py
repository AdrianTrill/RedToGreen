"""Builds the sandbox and proxy images from the Dockerfiles in this folder."""

import hashlib
from pathlib import Path

from docker import DockerClient
from docker.errors import ImageNotFound

FOLDER = Path(__file__).parent


def python_image(client: DockerClient, version: str) -> str:
    return _ensure(client, "python", {"PYTHON_VERSION": version})


def proxy_image(client: DockerClient) -> str:
    return _ensure(client, "proxy", {})


def _ensure(client: DockerClient, name: str, build_args: dict[str, str]) -> str:
    """Build the image unless one with the same contents exists, and return its tag."""
    context = FOLDER / name
    digest = hashlib.sha256(repr(sorted(build_args.items())).encode())
    for file in sorted(context.iterdir()):
        digest.update(file.read_bytes())
    tag = f"redtogreen/{name}:{digest.hexdigest()[:12]}"
    try:
        client.images.get(tag)
    except ImageNotFound:
        client.images.build(path=str(context), tag=tag, buildargs=build_args, rm=True)
    return tag
