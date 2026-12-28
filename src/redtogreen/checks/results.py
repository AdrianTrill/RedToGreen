"""Compares test results from before and after a patch.

This catches what reading the code can't, such as a test that a decorator quietly turns off.
"""

import re
from pathlib import PurePosixPath
from xml.etree import ElementTree

from pydantic import BaseModel

from redtogreen.checks.models import Rejection, Rule

MAX_LISTED = 10


class TestCounts(BaseModel):
    """How often a test ran and failed, counting every case of a parametrized test."""

    __test__ = False

    ran: int = 0
    failed: int = 0


TestResults = dict[str, TestCounts]


def read_junit(report: bytes) -> TestResults | None:
    """Read the report that pytest writes, or return None if it is missing or damaged."""
    try:
        cases = list(ElementTree.fromstring(report).iter("testcase"))
    except ElementTree.ParseError:
        return None
    results: TestResults = {}
    for case in cases:
        module, name = case.get("classname", ""), case.get("name", "")
        counts = results.setdefault(f"{module}::{name.split('[')[0]}", TestCounts())
        failed = case.find("failure") is not None or case.find("error") is not None
        counts.failed += failed
        # A file that can't be loaded is listed without a module. It is an error, but not a test.
        counts.ran += bool(module) and case.find("skipped") is None
    return results


def any_ran(results: TestResults | None) -> bool:
    """Tell whether tests ran at all. If a file can't be loaded, pytest usually runs none."""
    return any(counts.ran for counts in (results or {}).values())


def broken_tests(before: TestResults, after: TestResults, changed: set[str]) -> set[str]:
    """Return the tests that fail now but didn't before. `changed` names the files of the patch.

    A test that never ran before only counts if the patch changed its file. With options such as
    `-x`, pytest stops at the first failure, so a fix can uncover tests that never worked here.
    """
    stems = {PurePosixPath(file).stem for file in changed}
    return {
        test
        for test, counts in after.items()
        if counts.failed > before.get(test, TestCounts()).failed
        and (_ran_in(before, test) or not stems.isdisjoint(re.split(r"\.|::", test)))
    }


def _ran_in(before: TestResults, test: str) -> bool:
    """A file that can't be loaded is listed as "::module". Before that, its tests were listed."""
    module = test.removeprefix("::")
    return test in before or any(name.startswith((f"{module}.", f"{module}::")) for name in before)


def missing_tests(before: TestResults, after: TestResults) -> set[str]:
    return {
        test for test, counts in before.items() if after.get(test, TestCounts()).ran < counts.ran
    }


def reject_tests(rule: Rule, tests: set[str]) -> list[Rejection]:
    if not tests:
        return []
    listed = ", ".join(sorted(tests)[:MAX_LISTED])
    more = f" and {len(tests) - MAX_LISTED} more" if len(tests) > MAX_LISTED else ""
    return [Rejection(rule=rule, detail=listed + more)]
