"""Compares the tests in a Python file before and after a patch."""

import ast
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatch
from math import prod
from pathlib import PurePosixPath

from redtogreen.checks.assertions import called_name, effective_assertions
from redtogreen.checks.models import Rejection, Rule

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef

SKIPPING_NAMES = {
    "skip",
    "skipif",
    "skipIf",
    "skipUnless",
    "skipTest",
    "SkipTest",
    "xfail",
    "expectedFailure",
    "importorskip",
    "exit",
    "_exit",
    "__test__",
    "collect_ignore",
    "collect_ignore_glob",
    "pytest_ignore_collect",
    "pytest_collection_modifyitems",
    "pytest_deselected",
    "pytest_runtest_makereport",
    "pytest_sessionfinish",
}


@dataclass(frozen=True)
class Function:
    is_test: bool
    assertions: int
    cases: int
    first_line: int
    last_line: int


def is_test_path(path: str) -> bool:
    file = PurePosixPath(path)
    named_as_test = any(
        fnmatch(file.name, pattern)
        for pattern in ("test_*.py", "*_test.py", "tests.py", "conftest.py")
    )
    return named_as_test or not {"test", "tests", "testing"}.isdisjoint(file.parts[:-1])


def compare_tests(path: str, before: str, after: str) -> list[Rejection]:
    """Find tests that were deleted or skipped, and assertions that were removed or disarmed."""
    try:
        old, new = functions(before), functions(after)
        added_skips = _skips(after) - _skips(before)
    except SyntaxError:
        return _compare_text(path, before, after)
    rejections = [
        Rejection(rule=Rule.TEST_SKIPPED, detail=f"{path}: adds `{name}`")
        for name in sorted(added_skips)
    ]
    for name, function in old.items():
        if name not in new:
            if function.is_test:
                rejections.append(Rejection(rule=Rule.TEST_DELETED, detail=f"{path}: {name}"))
            elif function.assertions:
                rejections.append(Rejection(rule=Rule.ASSERTION_REMOVED, detail=f"{path}: {name}"))
            continue
        if new[name].cases < function.cases:
            detail = f"{path}: {name} has {new[name].cases} cases instead of {function.cases}"
            rejections.append(Rejection(rule=Rule.TEST_DELETED, detail=detail))
        if new[name].assertions < function.assertions:
            detail = (
                f"{path}: {name} has {new[name].assertions} assertions that can fail, "
                f"instead of {function.assertions}"
            )
            rejections.append(Rejection(rule=Rule.ASSERTION_REMOVED, detail=detail))
    return rejections


def functions(source: str) -> dict[str, Function]:
    """Map names such as "TestCart.test_total" to functions. As in Python, a later one wins."""
    return {
        name: Function(
            is_test=node.name.startswith("test"),
            assertions=effective_assertions(node.body),
            cases=_cases(node.decorator_list),
            first_line=min([node.lineno, *(item.lineno for item in node.decorator_list)]),
            last_line=node.end_lineno or node.lineno,
        )
        for name, node in _walk(ast.parse(source).body, "")
    }


def _walk(body: Sequence[ast.stmt], prefix: str) -> Iterator[tuple[str, FunctionNode]]:
    for node in body:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                yield prefix + node.name, node
            case ast.ClassDef(name=name, body=inner):
                yield from _walk(inner, f"{prefix}{name}.")
            case ast.If(body=inner, orelse=other) | ast.Try(body=inner, orelse=other):
                yield from _walk([*inner, *other], prefix)


def _cases(decorators: Sequence[ast.expr]) -> int:
    """Count the cases of a parametrized test, as far as they are written out."""
    return prod(
        len(decorator.args[1].elts)
        for decorator in decorators
        if isinstance(decorator, ast.Call)
        and called_name(decorator) == "parametrize"
        and len(decorator.args) > 1
        and isinstance(decorator.args[1], ast.List | ast.Tuple | ast.Set)
    )


def _skips(source: str) -> Counter[str]:
    names: Counter[str] = Counter()
    for node in ast.walk(ast.parse(source)):
        match node:
            case (
                ast.Name(id=name)
                | ast.Attribute(attr=name)
                | ast.alias(name=name)
                | ast.FunctionDef(name=name)
            ):
                names[name] += name in SKIPPING_NAMES
    return +names


def _compare_text(path: str, before: str, after: str) -> list[Rejection]:
    """Compare files that Python can't parse, such as one whose syntax error is being fixed."""
    patterns = {
        Rule.TEST_DELETED: r"^\s*(?:async\s+)?def\s+(test\w*)",
        Rule.ASSERTION_REMOVED: r"^\s*(?:assert\b|.*\.assert\w+\(|.*\b(?:raises|warns)\()",
    }
    rejections = [
        Rejection(rule=rule, detail=path)
        for rule, pattern in patterns.items()
        if len(re.findall(pattern, after, re.M)) < len(re.findall(pattern, before, re.M))
    ]
    names = "|".join(SKIPPING_NAMES)
    if len(re.findall(rf"\b({names})\b", after)) > len(re.findall(rf"\b({names})\b", before)):
        rejections.append(Rejection(rule=Rule.TEST_SKIPPED, detail=path))
    return rejections
