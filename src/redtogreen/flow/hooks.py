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
from pydantic import BaseModel, ConfigDict, ValidationError

from redtogreen.gitrepo import GitError, GitRepo
from redtogreen.sandbox import Sources

CONFIG = ".pre-commit-config.yaml"
DOWNLOADS = "downloads.tar"
ON_GITHUB = re.compile(r"https://github\.com/([\w-][\w.-]*)/([\w-][\w.-]*?)(?:\.git)?/?")
REVISION = re.compile(r"\w[\w./+-]*")
MAX_REPOSITORIES = 40
WORKS_HERE = {"python", "python_venv", "system", "script", "pygrep", "fail", "unsupported"}


class _Check(BaseModel):
    id: str
    language: str = ""

    @property
    def works_here(self) -> bool:
        """Other languages would need more downloads than the sandbox allows."""
        return self.language in WORKS_HERE


class _Source(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)

    repo: str
    rev: str = ""
    hooks: list[_Check] = []


class _Config(BaseModel):
    repos: list[_Source] = []


def with_hooks(repo: GitRepo, tree: str, cache: Path) -> Sources:
    """Return a version of the project together with the checks that its pre-commit setup needs."""
    files = repo.archive(tree)
    config = _read_config(repo, tree)
    hooks: list[tuple[str, GitRepo]] = []
    local = [check for source in config.repos if source.repo == "local" for check in source.hooks]
    skip = [check.id for check in local if not check.works_here]
    for owner, name, revision in _wanted(config):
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


def _read_config(repo: GitRepo, tree: str) -> _Config:
    try:
        return _Config.model_validate(yaml.safe_load(repo.read(CONFIG, tree)))
    except (GitError, yaml.YAMLError, ValidationError):
        return _Config()


def _wanted(config: _Config) -> list[tuple[str, str, str]]:
    """Return owner, name and revision of the repositories, and check them: they are untrusted."""
    found = [(ON_GITHUB.fullmatch(source.repo), source.rev) for source in config.repos]
    return [
        (match[1], match[2], revision)
        for match, revision in found[:MAX_REPOSITORIES]
        if match and REVISION.fullmatch(revision)
    ]


def _unusable(hook: GitRepo) -> list[str]:
    try:
        entries = yaml.safe_load(hook.read(".pre-commit-hooks.yaml")) or []
        checks = [_Check.model_validate(entry) for entry in entries]
    except (GitError, yaml.YAMLError, TypeError, ValidationError):
        return []
    return [check.id for check in checks if not check.works_here]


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
