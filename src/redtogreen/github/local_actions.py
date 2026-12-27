"""Unfolds a project's own composite actions, so that their commands run like any other step.

Such an action is a file in the project with a list of steps and some inputs.
"""

from collections.abc import Callable, Iterator
from pathlib import PurePosixPath
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError

from redtogreen.github.step import Call, Step

MAX_DEPTH = 5

ReadFile = Callable[[str], str | None]


class _Input(BaseModel):
    default: Any = ""


class _Runs(BaseModel):
    using: str
    steps: list[Step] = Field(default_factory=list)


class _Action(BaseModel):
    inputs: dict[str, _Input] = Field(default_factory=dict)
    runs: _Runs


def unfold(steps: list[Step], read: ReadFile, depth: int = 0) -> list[Step]:
    """Replace every step that uses a composite action of the project by the action's steps."""
    return [inner for step in steps for inner in _unfold_one(step, read, depth)]


def _unfold_one(step: Step, read: ReadFile, depth: int) -> Iterator[Step]:
    action = _load(step.uses, read) if step.uses and depth < MAX_DEPTH else None
    if action is None:
        yield step
        return
    defaults = {name: given.default for name, given in action.inputs.items()}
    call = Call(condition=step.condition, inputs={**defaults, **step.inputs})
    for inner in unfold(action.runs.steps, read, depth + 1):
        yield inner.model_copy(update={"calls": [call, *inner.calls]})


def _load(uses: str, read: ReadFile) -> _Action | None:
    if not uses.startswith("./"):
        return None
    for name in ("action.yml", "action.yaml"):
        text = read(str(PurePosixPath(uses) / name))
        if text is None:
            continue
        try:
            action = _Action.model_validate(yaml.safe_load(text))
        except (yaml.YAMLError, ValidationError):
            return None
        return action if action.runs.using == "composite" else None
    return None
