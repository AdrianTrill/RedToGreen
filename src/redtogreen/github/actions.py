"""Translates common ready-made actions into the commands that they run.

Actions can't run in the sandbox. But some only install or call a Python tool, and then a command
does the same.
"""

import re
from collections.abc import Callable, Mapping
from shlex import quote

Inputs = Mapping[str, str]


def as_command(action: str, inputs: Inputs) -> str | None:
    """Return the command for an action such as "pre-commit/action@v3.0.1", if it is known."""
    name, _, revision = action.partition("@")
    translate = ACTIONS.get(name.lower())
    return translate({"revision": revision.removeprefix("v"), **inputs}) if translate else None


def _package(name: str, version: str) -> str:
    """Name a package for pip, with the version unless it is something like "latest"."""
    if re.fullmatch(r"\d+(\.\w+)+", version):
        return f"{name}=={version}"
    return quote(f"{name}{version}") if re.match(r"[=<>~]", version) else name


def _pre_commit(inputs: Inputs) -> str:
    arguments = inputs.get("extra_args") or "--all-files"
    return f"pip install pre-commit\npre-commit run --show-diff-on-failure {arguments}"


def _black(inputs: Inputs) -> str:
    options = inputs.get("options") or "--check --diff"
    package = _package("black", inputs.get("version") or inputs["revision"])
    return f"pip install {package}\nblack {options} {inputs.get('src') or '.'}"


def _ruff(inputs: Inputs) -> str:
    package = _package("ruff", inputs.get("version", ""))
    return f"pip install {package}\nruff {inputs.get('args') or 'check'} {inputs.get('src') or ''}"


def _isort(inputs: Inputs) -> str:
    package = _package("isort", inputs.get("isort-version") or inputs.get("isortversion", ""))
    configuration = inputs.get("configuration") or "--check-only --diff"
    return f"pip install {package}\nisort {configuration} {inputs.get('sort-paths') or '.'}"


def _typos(inputs: Inputs) -> str:
    package = _package("typos", inputs["revision"])
    config = f"--config {inputs['config']} " if inputs.get("config") else ""
    return f"pip install {package}\ntypos {config}{inputs.get('files') or '.'}"


def _codespell(inputs: Inputs) -> str:
    return f"pip install codespell\ncodespell {inputs.get('path') or '.'}"


def _poetry(inputs: Inputs) -> str:
    version = inputs.get("version") or inputs.get("poetry-version") or ""
    return f"pip install {_package('poetry', version)}"


ACTIONS: Mapping[str, Callable[[Inputs], str]] = {
    "pre-commit/action": _pre_commit,
    "psf/black": _black,
    "chartboost/ruff-action": _ruff,
    "astral-sh/ruff-action": _ruff,
    "isort/isort-action": _isort,
    "crate-ci/typos": _typos,
    "codespell-project/actions-codespell": _codespell,
    "snok/install-poetry": _poetry,
    "abatilo/actions-poetry": _poetry,
}
