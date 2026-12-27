"""Lets pre-commit work in the sandbox, which can't reach GitHub.

pre-commit downloads its checks from GitHub. Here the host downloads exactly the versions that the
project asks for, and the sandbox gets copies. Git in the sandbox then uses those copies whenever
something asks for GitHub.
"""

import io
import re
import tarfile
from pathlib import Path

import yaml

from redtogreen.gitrepo import GitError, GitRepo
from redtogreen.sandbox import Sources

CONFIG = ".pre-commit-config.yaml"
DOWNLOADS = "downloads.tar"
ON_GITHUB = re.compile(r"https://github\.com/([\w-][\w.-]*)/([\w-][\w.-]*?)(?:\.git)?/?")
REVISION = re.compile(r"\w[\w./+-]*")
MAX_REPOSITORIES = 40
WORKS_HERE = {"python", "python_venv", "system", "script", "pygrep", "fail", "unsupported"}


def with_hooks(repo: GitRepo, tree: str, cache: Path) -> Sources:
    """Return a version of the project together with the checks that its pre-commit setup needs."""
    files = repo.archive(tree)
    hooks: list[tuple[str, GitRepo]] = []
    skip: list[str] = []
    for owner, name, revision in _wanted(repo, tree):
        path = cache / f"{owner}__{name}__{revision.replace('/', '_')}.git"
        try:
            hook = GitRepo.open(path, f"https://github.com/{owner}/{name}.git", revision)
            hook.tag(revision)
            skip += _unusable(hook)
        except GitError:
            continue
        hooks.append((f"{owner}/{name}", hook))
    env = {"SKIP": ",".join(skip)} if skip else {}
    return Sources(files=files, github_copies=_bundle(hooks), env=env, downloads=cache / DOWNLOADS)


def _wanted(repo: GitRepo, tree: str) -> list[tuple[str, str, str]]:
    """Read owner, name and revision from the project's file, and check them: it is untrusted."""
    try:
        config = yaml.safe_load(repo.read(CONFIG, tree))
        entries = [
            (str(item["repo"]), str(item["rev"])) for item in config["repos"] if "rev" in item
        ]
    except (GitError, yaml.YAMLError, KeyError, TypeError):
        return []
    found = [(ON_GITHUB.fullmatch(url), revision) for url, revision in entries]
    return [
        (match[1], match[2], revision)
        for match, revision in found[:MAX_REPOSITORIES]
        if match and REVISION.fullmatch(revision)
    ]


def _unusable(hook: GitRepo) -> list[str]:
    """List checks written in languages that would need more downloads than the sandbox allows."""
    try:
        entries = yaml.safe_load(hook.read(".pre-commit-hooks.yaml")) or []
        return [str(item["id"]) for item in entries if item.get("language") not in WORKS_HERE]
    except (GitError, yaml.YAMLError, KeyError, TypeError, AttributeError):
        return []


def _bundle(hooks: list[tuple[str, GitRepo]]) -> bytes:
    """Pack the repositories so that both "owner/name" and "owner/name.git" lead to them."""
    if not hooks:
        return b""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, hook in hooks:
            archive.add(hook.path, arcname=name)
            link = tarfile.TarInfo(f"{name}.git")
            link.type, link.linkname = tarfile.SYMTYPE, name.split("/")[1]
            archive.addfile(link)
    return buffer.getvalue()
