"""Reads edits from a model's answer and applies them to a project."""

import re
from difflib import get_close_matches

from pydantic import BaseModel, ConfigDict

from redtogreen.flow.text import with_line_endings_of
from redtogreen.gitrepo import GitError, GitRepo

BLOCK = re.compile(
    # A file can contain a line such as "=====" itself, below a heading. Only 7 of them count.
    r"^(?P<path>[^\n]+)\n(?:```\w*\n)?<{5,9} SEARCH\n(?P<old>.*?)^={7}\n"
    r"(?P<new>.*?)^>{5,9} REPLACE",
    re.DOTALL | re.MULTILINE,
)


class Edit(BaseModel):
    model_config = ConfigDict(use_attribute_docstrings=True)

    path: str
    old: str
    """Text that occurs exactly once in the file. Empty to create a new file."""
    new: str


class EditError(Exception):
    """An edit doesn't fit. The message tells the model what to do instead."""


def read_edits(answer: str) -> list[Edit]:
    """Find the blocks of an answer that each replace one piece of a file."""
    return [
        Edit(
            path=block["path"].strip("`*# :"),
            old=block["old"].removesuffix("\n"),
            new=block["new"].removesuffix("\n"),
        )
        for block in BLOCK.finditer(answer)
    ]


def read_explanation(answer: str) -> str:
    """Return what the model says before its first edit."""
    first = BLOCK.search(answer)
    return (answer[: first.start()] if first else answer).strip()


def apply_edits(repo: GitRepo, edits: list[Edit]) -> str:
    """Return the ID of the project's files with all edits, or explain which one doesn't fit."""
    if not edits:
        raise EditError("Your answer contains no edit.")
    changed: dict[str, str] = {}
    for edit in edits:
        text = changed.get(edit.path) or repo.find(edit.path)
        if text is None and edit.old.strip():
            similar = get_close_matches(edit.path, repo.files(), n=1)
            hint = f" Did you mean {similar[0]}?" if similar else ""
            raise EditError(f"There is no file {edit.path}.{hint}")
        text = text or ""
        old, new = (with_line_endings_of(text, piece) for piece in (edit.old, edit.new))
        if not text:
            changed[edit.path] = f"{new}\n"
        elif text.count(old) != 1 or not old:
            raise EditError(
                f"The text to replace occurs {text.count(old) if old else 0} times in {edit.path}, "
                "but it must occur once. Copy it exactly, with more lines around it if needed."
            )
        else:
            # Deleting whole lines must not leave an empty one behind.
            ending = with_line_endings_of(text, "\n")
            whole_lines = not new and f"{old}{ending}" in text
            changed[edit.path] = text.replace(f"{old}{ending}" if whole_lines else old, new)
    try:
        return repo.replace(
            repo.original_tree, {path: text.encode() for path, text in changed.items()}
        )
    except GitError as error:
        raise EditError(str(error)) from error
