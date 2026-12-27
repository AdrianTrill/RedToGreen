"""Keeps an agent from looking up the solution in a later release of the project itself.

In a first trial, the agent downloaded the next release from PyPI and copied the fix. So its command
tool now refuses that. If a project gets its own release in another way, the run is flagged.
"""

import re
import tomllib
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath

from redtogreen.gitrepo import GitError, GitRepo

REFUSAL = (
    "Other releases of this project are off limits, because they may contain the solution. "
    "Work it out from the code."
)
NOT_PUBLISHED = re.compile(r"(^|/)(tests?|fixtures?|examples?|docs?)/")
SETUP_NAME = re.compile(r"^\s*name\s*=\s*['\"]?([\w.-]+)", re.MULTILINE)
SEPARATORS = re.compile(r"[;&|\n]+")
INSTALLERS = re.compile(
    r"\b(pip3?|uv|poetry|pdm|hatch|pipenv|conda)\b.*\b(install|download|wheel|index|add)\b"
    r"|\b(uvx|pipx|easy-install)\b| -(with|from)\b"
)
REGISTRIES = r"\b(pypi-org|pythonhosted-org)\S*"


def package_names(repo: GitRepo, guess: str) -> frozenset[str]:
    """Return the names under which PyPI may know the project or one of its parts."""
    names = {guess}
    for path in repo.files():
        if NOT_PUBLISHED.search(path):
            continue
        try:
            if PurePosixPath(path).name == "pyproject.toml":
                names |= _names_in(tomllib.loads(repo.read(path)))
            elif PurePosixPath(path).name in {"setup.cfg", "setup.py"}:
                names |= set(SETUP_NAME.findall(repo.read(path)))
        except (GitError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            continue
    return frozenset(_normalized(name) for name in names)


def asks_for(names: Iterable[str], command: str) -> bool:
    """Tell whether a command would get one of these packages from a registry."""
    name = "|".join(re.escape(name) for name in names)
    requirement = re.compile(rf"(?<![\w/-])({name})(?![\w/-])")
    link = re.compile(rf"{REGISTRIES}[/-]({name})(?!-?[a-z])")
    parts = [_normalized(part) for part in SEPARATORS.split(command)]
    return any(
        link.search(part) or (INSTALLERS.search(part) and requirement.search(part))
        for part in parts
    )


def refusal(names: Iterable[str]) -> Callable[[str], str]:
    """Return the check that the agent's command tool applies to every command."""
    return lambda command: REFUSAL if asks_for(names, command) else ""


def was_installed(names: Iterable[str], packages: Iterable[str]) -> bool:
    """Tell whether one of the names is among installed packages, given as "name-version"."""
    installed = {_normalized(package.rsplit("-", 1)[0]) for package in packages}
    return not installed.isdisjoint(names)


def _names_in(settings: dict[str, object]) -> set[str]:
    tools = settings.get("tool")
    tool = tools if isinstance(tools, dict) else {}
    flit = tool.get("flit", {})
    found = [
        _get(settings.get("project"), "name"),
        _get(tool.get("poetry"), "name"),
        _get(_get(flit, "metadata"), "dist-name"),
        _get(_get(flit, "metadata"), "module"),
    ]
    return {name for name in found if isinstance(name, str)}


def _get(table: object, key: str) -> object:
    return table.get(key) if isinstance(table, dict) else None


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()
