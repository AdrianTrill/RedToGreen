"""Picks the parts of a project that matter for a failure, so that a question stays short.

A small model can't search a project on its own, and it gets lost in long files. So plain code
follows the traces in the log: the places it names, and the code that a failed test uses.
"""

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from redtogreen.checks.testfile import is_test_path
from redtogreen.gitrepo import GitRepo

MARGIN = 25
SHORT_FILE = 120
"""Up to this many lines, a file is shown as a whole."""
LONGEST_DEFINITION = 120
MAX_DEFINITIONS = 12
COMMON = 8
"""A name with more definitions than this says nothing about where to look."""

PLACE = re.compile(
    r"(?:File \"(?P<traced>[^\"]+)\", line (?P<at>\d+))"
    r"|(?P<path>[\w./+-]+\.(?:pyi?|toml|cfg|ini|txt|ya?ml|json|md|rst|ts|js|sh)\b)(?::(?P<line>\d+))?"
)
WORK_FOLDER = re.compile(r"/home/runner/work/[^/\s]+/[^/\s]+/|/workspace/")
FAILED_TEST = re.compile(r"^(?:FAILED|ERROR) (?P<file>\S+?\.py)::(?P<name>[\w:]+)", re.MULTILINE)
DEFINITION = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


@dataclass
class Excerpt:
    path: str
    lines: list[str]
    shown: set[int] = field(default_factory=set)
    """The numbers of the lines to show, starting at 1."""

    def add(self, first: int, last: int) -> None:
        if len(self.lines) <= SHORT_FILE:
            first, last = 1, len(self.lines)
        self.shown.update(range(max(1, first), min(len(self.lines), last) + 1))

    def __str__(self) -> str:
        if not self.shown:
            return f"File {self.path} is too long to show."
        parts: list[str] = []
        for first, last in _ranges(sorted(self.shown)):
            whole = first == 1 and last == len(self.lines)
            where = "" if whole else f", lines {first} to {last} of {len(self.lines)}"
            text = "\n".join(self.lines[first - 1 : last])
            parts.append(f"File {self.path}{where}:\n```\n{text}\n```")
        return "\n\n".join(parts)


def find_excerpts(repo: GitRepo, log: str, room: int) -> list[Excerpt]:
    """Return what to show of the project, the most important first, in at most `room` characters.

    Errors are at the end of a log, so the last places count most.
    """
    excerpts: dict[str, Excerpt] = {}
    paths = repo.files()
    for path, first, last in _wanted(repo, paths, WORK_FOLDER.sub("", log)):
        excerpt = excerpts.get(path) or _open(repo, path)
        if excerpt is None:
            continue
        before = set(excerpt.shown)
        excerpt.add(first, last)
        others = sum(len(str(other)) for other in excerpts.values() if other is not excerpt)
        if others + len(str(excerpt)) > room:
            excerpt.shown = before
            continue
        excerpts[path] = excerpt
    return list(excerpts.values())


def _open(repo: GitRepo, path: str) -> Excerpt | None:
    text = repo.find(path)
    return Excerpt(path, text.splitlines()) if text else None


def _wanted(repo: GitRepo, paths: list[str], log: str) -> Iterator[tuple[str, int, int]]:
    """Name files and line ranges, the most important first."""
    places = dict.fromkeys(_places(paths, log))
    exact = [(path, line) for path, line in places if line]
    for path, line in exact:
        yield path, line - MARGIN, line + MARGIN
    yield from _used_by_failed_tests(repo, paths, log)
    for path, line in places:
        if not line:
            yield path, 1, SHORT_FILE


def _places(paths: list[str], log: str) -> Iterator[tuple[str, int]]:
    known = set(paths)
    for found in reversed(list(PLACE.finditer(log))):
        name = (found["traced"] or found["path"]).removeprefix("./")
        fitting = [name] if name in known else [path for path in paths if path.endswith(f"/{name}")]
        if len(fitting) == 1:
            yield fitting[0], int(found["at"] or found["line"] or 0)


def _used_by_failed_tests(
    repo: GitRepo, paths: list[str], log: str
) -> Iterator[tuple[str, int, int]]:
    """Find the definitions of what the failed tests call. A log often only shows the test."""
    failures = list(FAILED_TEST.finditer(log))
    if not failures:
        return
    texts = repo.python_files()
    used: dict[str, None] = {}
    for failed in failures:
        fitting = [path for path in paths if path.endswith(failed["file"])]
        tree = _parse(texts.get(fitting[0])) if len(fitting) == 1 else None
        if tree is None:
            continue
        name = failed["name"].split("::")[-1]
        for node in ast.walk(tree):
            if isinstance(node, DEFINITION) and node.name == name:
                yield fitting[0], node.lineno, min(node.lineno + LONGEST_DEFINITION, _end(node))
                used.update(dict.fromkeys(_names(node)))
    defined: dict[str, list[tuple[str, int, int]]] = {}
    for path, text in texts.items():
        if is_test_path(path) or not any(name in text for name in used):
            continue
        for node in ast.walk(_parse(text) or ast.Module([], [])):
            if isinstance(node, DEFINITION) and node.name in used:
                last = min(node.lineno + LONGEST_DEFINITION, _end(node))
                defined.setdefault(node.name, []).append((path, node.lineno, last))
    rare = sorted((places for places in defined.values() if len(places) <= COMMON), key=len)
    yield from [place for places in rare for place in places][:MAX_DEFINITIONS]


def _names(node: ast.AST) -> Iterator[str]:
    for inner in ast.walk(node):
        if isinstance(inner, ast.Name):
            yield inner.id
        elif isinstance(inner, ast.Attribute):
            yield inner.attr


def _end(node: DEFINITION) -> int:
    return node.end_lineno or node.lineno


def _parse(text: str | None) -> ast.Module | None:
    try:
        return ast.parse(text or "")
    except (SyntaxError, ValueError):
        return None


def _ranges(numbers: list[int]) -> Iterator[tuple[int, int]]:
    first = previous = numbers[0]
    for number in numbers[1:]:
        if number != previous + 1:
            yield first, previous
            first = number
        previous = number
    yield first, previous
