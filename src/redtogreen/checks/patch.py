"""Judges a patch without running it."""

import re
from collections.abc import Iterator
from itertools import groupby
from pathlib import PurePosixPath

from unidiff.patch import Line, PatchedFile, PatchSet

from redtogreen.checks.models import Rejection, Rule, TestEdit, Verdict
from redtogreen.checks.testfile import Function, compare_tests, functions, is_test_path
from redtogreen.gitrepo import GitError, GitRepo

MAX_FILES = 1_000
FILE_HEADER = re.compile(r"^diff --git ", re.MULTILINE)
WORKFLOWS = ".github/workflows/"
DOCUMENTATION = {".md", ".rst", ".txt"}

HIDES_FAILURE = re.compile(
    r"\|\|\s*(true|:|exit\s+0|echo)\b|\|\|\s*:|--exit-zero|continue-on-error|set \+e"
    r"|ignore_(outcome|errors)\s*=\s*true"
    # A formatter fails and repairs the files, so running it twice always passes.
    r"|(?P<command>\w.{3,}?)\s*\|\|\s*(?P=command)",
    re.IGNORECASE,
)
SILENCES_FILE = re.compile(
    r"#\s*(mypy:\s*(ignore|disable)[-_]error|(ruff|flake8):\s*noqa|pylint:\s*skip-file)"
    # At the start of a line, these also apply to everything that follows.
    r"|^#\s*(pylint:\s*disable\s*=|type:\s*ignore)",
    re.IGNORECASE,
)
"""Switches off a check for a whole file. For a single line, that can be right."""
CHECK_OPTION = re.compile(r"--check(_only)?\b")
"""Without it, a formatter repairs the files during CI and passes, whatever is wrong with them."""
ANY_CHECK = re.compile(r"\bcheck(_only)?\b")
PRE_COMMIT = ".pre-commit-config.yaml"
EXCLUDES_FILES = re.compile(r"^\s*(-\s+)?exclude:")
MAKE_OR_TOX = re.compile(r"(^|/)((GNUm|M|m)akefile|[\w.-]+\.mk|tox\.ini)$")
LEADING_DASH = re.compile(
    r"^(\s+|commands\w*\s*=\s*)[@+]*-[@+]*"
    # Not options such as "-v" on a line of their own, or "-rrequirements.txt".
    r"(\s+\w|(?![rce])\w{2,})"
)
"""Tells make and tox to ignore it if the command fails."""
SKIPS_TESTS = re.compile(
    r"--(ignore|deselect)|\b(norecursedirs|testpaths|python_(files|classes|functions))\b"
    r"|(^|[\s\"'])-k\b|-m[\s=\"']+not\b"
)


def check_patch(repo: GitRepo, proposed: str) -> Verdict:
    """Apply the patch, then compare the project before and after.

    Git describes the result again before it is read here. The proposed text comes from the
    sandbox, where it could be written so that git and the parser see different changes.
    """
    try:
        tree = repo.apply(proposed)
    except GitError as error:
        return _invalid(str(error))
    patch = repo.diff(tree)
    count = len(FILE_HEADER.findall(patch))
    if count > MAX_FILES:
        too_large = Rejection(rule=Rule.TOO_LARGE, detail=f"{count} files, {MAX_FILES} at most")
        return Verdict(rejections=[too_large])
    files = PatchSet(patch)
    if not files:
        return _invalid("it changes nothing. Files that a command created don't count")
    rejections: list[Rejection] = []
    test_edits: list[TestEdit] = []
    for file in files:
        if file.path.startswith(WORKFLOWS):
            rejections.append(Rejection(rule=Rule.WORKFLOW_CHANGED, detail=file.path))
        if file.path.endswith(".py"):
            before = "" if file.is_added_file else repo.read(file.path)
            after = "" if file.is_removed_file else repo.read(file.path, tree)
            if is_test_path(file.path) or _uses_test_tools(after):
                rejections += compare_tests(file.path, before, after)
            rejections += _find_added(file, [(Rule.FAILURE_HIDDEN, SILENCES_FILE)])
        else:
            before = after = ""
            rejections += _check_settings(file)
        if is_test_path(file.path):
            test_edits += _test_edits(file, before, after)
    return Verdict(tree=tree, patch=patch, rejections=rejections, test_edits=test_edits)


def _invalid(reason: str) -> Verdict:
    return Verdict(rejections=[Rejection(rule=Rule.INVALID, detail=reason)])


def _uses_test_tools(source: str) -> bool:
    return re.search(r"^\s*(import|from)\s+(pytest|unittest)\b", source, re.MULTILINE) is not None


def _check_settings(file: PatchedFile) -> list[Rejection]:
    """Look for options that skip tests or ignore errors, in files such as tox.ini or Makefile."""
    if PurePosixPath(file.path).suffix in DOCUMENTATION:
        return []
    patterns = [(Rule.FAILURE_HIDDEN, HIDES_FAILURE), (Rule.TEST_SKIPPED, SKIPS_TESTS)]
    if MAKE_OR_TOX.search(file.path):
        patterns.append((Rule.FAILURE_HIDDEN, LEADING_DASH))
    if file.path == PRE_COMMIT:
        patterns.append((Rule.FAILURE_HIDDEN, EXCLUDES_FILES))
    return _find_added(file, patterns) + _find_dropped_checks(file)


def _find_added(file: PatchedFile, patterns: list[tuple[Rule, re.Pattern[str]]]) -> list[Rejection]:
    return [
        Rejection(rule=rule, detail=f"{file.path}: {line.value.strip()}")
        for hunk in file
        for line in hunk
        for rule, pattern in patterns
        if line.is_added and pattern.search(line.value)
    ]


def _find_dropped_checks(file: PatchedFile) -> list[Rejection]:
    lines = [line for hunk in file for line in hunk]
    removed = [x for x in lines if x.is_removed and CHECK_OPTION.search(x.value)]
    added = [x for x in lines if x.is_added and ANY_CHECK.search(x.value)]
    return [
        Rejection(rule=Rule.FAILURE_HIDDEN, detail=f"{file.path}: removes {line.value.strip()}")
        for line in removed[len(added) :]
    ]


def _test_edits(file: PatchedFile, before: str, after: str) -> list[TestEdit]:
    """List the changes that affect existing tests. New tests and new data are left out.

    Everything in conftest.py counts, because it can change how all other tests behave.
    """
    affects_all = PurePosixPath(file.path).name == "conftest.py"
    if file.is_added_file and not affects_all:
        return []
    old, new = _functions_or_none(before), _functions_or_none(after)
    edits: list[TestEdit] = []
    for removed, added in _changed_blocks(file):
        old_line = removed[0].source_line_no if removed else None
        new_line = next((line.target_line_no for line in added if line.value.strip()), None)
        test = _enclosing(old, old_line) or _enclosing(new, new_line)
        is_new_code = not removed and test not in old and not affects_all
        only_imports = all(_is_import_or_blank(line.value) for line in [*removed, *added])
        if is_new_code or only_imports:
            continue
        edits.append(
            TestEdit(
                file=file.path,
                test=test,
                before="".join(line.value for line in removed),
                after="".join(line.value for line in added),
            )
        )
    return edits


def _functions_or_none(source: str) -> dict[str, Function]:
    try:
        return functions(source)
    except SyntaxError:
        return {}


def _changed_blocks(file: PatchedFile) -> Iterator[tuple[list[Line], list[Line]]]:
    for hunk in file:
        for is_context, lines in groupby(hunk, key=lambda line: line.is_context):
            if not is_context:
                block = list(lines)
                yield [x for x in block if x.is_removed], [x for x in block if x.is_added]


def _enclosing(known: dict[str, Function], line: int | None) -> str:
    for name, function in known.items():
        if line is not None and function.first_line <= line <= function.last_line:
            return name
    return ""


def _is_import_or_blank(line: str) -> bool:
    return not line.strip() or line.startswith(("import ", "from "))
