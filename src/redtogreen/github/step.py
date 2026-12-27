"""A step as a workflow file describes it, before any value is filled in."""

from typing import Any

from pydantic import BaseModel, Field


class Call(BaseModel):
    """The use of one of the project's own actions, which contains further steps."""

    condition: str | bool
    inputs: dict[str, Any]


class Step(BaseModel):
    name: str | None = None
    condition: str | bool = Field(default=True, alias="if")
    run: str | None = None
    uses: str | None = None
    inputs: dict[str, Any] = Field(default_factory=dict, alias="with")
    env: dict[str, Any] = Field(default_factory=dict)
    folder: str | None = Field(default=None, alias="working-directory")
    calls: list[Call] = []
    """The project's own actions that this step is part of, the outermost first."""
