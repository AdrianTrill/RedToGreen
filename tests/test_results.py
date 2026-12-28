"""Compares real pytest reports, so the format is the one pytest really writes."""

import subprocess
import sys
from pathlib import Path

import pytest

from redtogreen.checks.results import (
    TestCounts,
    TestResults,
    broken_tests,
    missing_tests,
    read_junit,
)

BEFORE = """
import pytest

@pytest.mark.parametrize("n", [1, 2])
def test_cases(n):
    assert n > 0

def test_works():
    assert True

def test_fails():
    assert False
"""


def _results(folder: Path, source: str) -> TestResults:
    (folder / "test_it.py").write_text(source)
    report = folder / "report.xml"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        f"--junitxml={report}",
    ]
    subprocess.run([*command, "test_it.py"], cwd=folder, capture_output=True, check=False)
    results = read_junit(report.read_bytes())
    assert results is not None
    return results


@pytest.mark.parametrize(
    ("old", "new", "missing"),
    [
        pytest.param(
            "def test_works", "@pytest.fixture\ndef test_works", "test_works", id="fixture"
        ),
        pytest.param(
            "def test_works", "@(lambda f: 0)\ndef test_works", "test_works", id="replaced"
        ),
        pytest.param(
            "def test_fails", "@pytest.mark.skip\ndef test_fails", "test_fails", id="skipped"
        ),
        pytest.param("[1, 2]", "[1]", "test_cases", id="fewer cases"),
    ],
)
def test_tests_that_stop_running_are_noticed(
    tmp_path: Path, old: str, new: str, missing: str
) -> None:
    before = _results(tmp_path, BEFORE)
    after = _results(tmp_path, BEFORE.replace(old, new))

    assert missing_tests(before, after) == {f"test_it::{missing}"}


def test_newly_failing_tests_are_noticed_and_old_failures_are_not(tmp_path: Path) -> None:
    before = _results(tmp_path, BEFORE)
    after = _results(tmp_path, BEFORE.replace("n > 0", "n > 1"))

    assert broken_tests(before, after, changed=set()) == {"test_it::test_cases"}
    assert missing_tests(before, after) == set()


def test_uncovered_failure_only_counts_if_the_patch_wrote_the_test() -> None:
    """With `pytest -x`, the first failure stopped the run before the other tests."""
    before = {"tests.test_a::test_bug": TestCounts(ran=1, failed=1)}
    internet = {"tests.test_b.TestShop::test_internet": TestCounts(ran=1, failed=1)}
    after = {"tests.test_a::test_bug": TestCounts(ran=1), **internet}

    assert broken_tests(before, after, changed={"src/shop.py"}) == set()
    assert broken_tests(before, after, changed={"tests/test_b.py"}) == set(internet)


def test_changed_case_values_are_not_a_missing_test(tmp_path: Path) -> None:
    before = _results(tmp_path, BEFORE)
    after = _results(tmp_path, BEFORE.replace("[1, 2]", "[1, 3]"))

    assert missing_tests(before, after) == set()


def test_fixing_a_file_that_could_not_load_is_not_a_missing_test(tmp_path: Path) -> None:
    before = _results(tmp_path, "import missing_package\n" + BEFORE)
    after = _results(tmp_path, BEFORE)

    assert missing_tests(before, after) == set()
    assert broken_tests(after, before, changed=set()) == {"::test_it"}


def test_damaged_report_is_not_trusted() -> None:
    assert read_junit(b"<testsuites><testcase") is None
