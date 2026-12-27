import pytest

from redtogreen.checks.results import TestCounts
from redtogreen.flow.job import StepRun, failed_tests
from redtogreen.flow.text import excerpt, untrusted
from redtogreen.github.logs import clean_log
from redtogreen.sandbox import CommandResult


def test_github_timestamps_and_colors_are_removed() -> None:
    raw = "\ufeff2026-12-26T18:14:36.1545644Z \x1b[31mFAILED\x1b[0m tests/test_a.py::test_b\r\n"

    assert clean_log(raw) == "FAILED tests/test_a.py::test_b\n"


def test_excerpt_keeps_the_start_and_more_of_the_end() -> None:
    short = excerpt("a" * 500 + "b" * 500, 100)

    assert short == "a" * 20 + "\n[900 characters left out]\n" + "b" * 80


def test_untrusted_text_cannot_fake_its_own_end() -> None:
    first, second = (untrusted("log", "x").splitlines()[-1] for _ in range(2))

    assert first != second


def test_failed_tests_are_read_from_a_log() -> None:
    log = """
FAILED tests/unit/test_a.py::TestCart::test_total[1-2] - assert 1 == 2
FAILED tests/test_b.py::test_c
ERROR tests/test_d.py
"""

    assert failed_tests(log) == {
        "tests.unit.test_a.TestCart::test_total",
        "tests.test_b::test_c",
        "::tests.test_d",
    }


def test_tests_that_only_fail_in_the_sandbox_do_not_count() -> None:
    """A test that needs the internet fails here every time, with or without the fix."""
    run = StepRun(
        number=0,
        step="Run pytest",
        result=CommandResult(command="pytest", exit_code=1, output="", seconds=1),
        tests={
            "tests.test_a::test_bug": TestCounts(ran=1, failed=0),
            "tests.test_a::test_internet": TestCounts(ran=1, failed=1),
        },
    )

    assert not run.shows({"tests.test_a::test_bug"})
    assert run.shows({"tests.test_a::test_internet"})
    assert run.shows(set())


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("make: *** [Makefile:40: style] Error 1", "make: *** [Makefile:28: test] Error 1", True),
        ("app.py:12: error: Missing return", "app.py:13: error: Missing return", False),
        ("would reformat a.py\nwould reformat b.py", "would reformat b.py", False),
        ("nothing that looks like a problem", "error: no Docker", False),
    ],
)
def test_failure_is_a_new_one_if_every_known_error_is_gone(
    before: str, after: str, expected: bool
) -> None:
    earlier, now = (
        StepRun(
            number=0,
            step="Check",
            result=CommandResult(command="make check", exit_code=1, output=output, seconds=1),
        )
        for output in (before, after)
    )

    assert now.fails_differently_from(earlier) is expected


def test_file_that_loads_again_is_fixed_even_if_another_test_fails() -> None:
    error = {"::tests.test_b": TestCounts(failed=1)}
    result = CommandResult(command="pytest", exit_code=1, output="", seconds=1)
    interrupted = StepRun(number=0, step="Run pytest", result=result, tests=error)
    internet = {"tests.test_a::test_internet": TestCounts(ran=1, failed=1)}
    finished = interrupted.model_copy(update={"tests": internet})

    assert interrupted.shows({"::tests.test_a"}), "nothing ran, so it may not have been loaded"
    assert interrupted.shows({"::tests.test_b"})
    assert not finished.shows({"::tests.test_a"})
    assert not finished.shows({"::tests.test_b"}), "it loads now, even if it has no tests"
