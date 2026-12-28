"""Runs the steps of a workflow job in the sandbox and collects the test results."""

import re

from pydantic import BaseModel

from redtogreen.checks.results import TestResults, any_ran, read_junit
from redtogreen.github.logs import clean_log
from redtogreen.github.workflow import RunnableStep
from redtogreen.sandbox import CommandResult, Sandbox

REPORT = "report.xml"
PYTEST_FAILURE = re.compile(r"^(?:FAILED|ERROR) (\S+?\.py(?:::\S+)?)", re.MULTILINE)
ERROR = re.compile(
    r"\b(\w*errors?|\w*exception|failed|failures?|fatal|would (be )?reformat(ted)?)\b|\.pyi?:\d+",
    re.IGNORECASE,
)
PYTEST_COUNTS = re.compile(r"^=+ .*\bin [\d.]+s\b.*=+$")
NUMBER = re.compile(r"\d+")


class StepRun(BaseModel):
    number: int
    """Tells steps apart that have the same name."""
    step: str
    result: CommandResult
    tests: TestResults | None = None

    def shows(self, failed_tests: set[str]) -> bool:
        """Tell whether the failure from CI is visible in this run.

        Tests that need the internet always fail in the sandbox. So if CI named the tests that
        failed, only those count.
        """
        if self.result.passed:
            return False
        if not failed_tests or self.tests is None:
            return True
        return bool(self.not_fixed(failed_tests))

    def not_fixed(self, failed_tests: set[str]) -> list[str]:
        """Return those of the tests that still fail, or that are missing now."""
        results = self.tests or {}
        return sorted(test for test in failed_tests if _still_fails(test, results))


def error_lines(output: str) -> set[str]:
    """Return the lines that report a problem, without their numbers, because those often change.

    The last line of pytest only counts the failures, so it says nothing about which ones they are.
    """
    lines = clean_log(output).splitlines()
    return {
        NUMBER.sub("#", line).strip()
        for line in lines
        if ERROR.search(line) and not PYTEST_COUNTS.search(line)
    }


def _still_fails(test: str, results: TestResults) -> bool:
    """Look up a test that failed in CI. One that is missing hasn't been fixed.

    A file that couldn't be loaded is listed as "::module". Pytest loads all files before it runs
    the first test. So if any test ran and the file isn't listed, it loads now.
    """
    listed = [counts for name, counts in results.items() if _is_same(test, name)]
    if listed:
        return any(counts.failed for counts in listed)
    return not (test.startswith("::") and any_ran(results))


def _is_same(test: str, other: str) -> bool:
    """Compare two names of tests. One may start in a parent folder, as is common in monorepos.

    The log names tests from where pytest was started, the report from where its settings are.
    """
    short, long = sorted((test.removeprefix("::"), other.removeprefix("::")), key=len)
    return test.startswith("::") == other.startswith("::") and f".{long}".endswith(f".{short}")


def run_step(sandbox: Sandbox, step: RunnableStep, seconds: float) -> StepRun:
    """Run one step. Pytest writes a report on the side, whatever command starts it."""
    if step.command is None:
        raise ValueError(f"{step.label} is an action, not a command, so it can't run here")
    report_file = f"{sandbox.scratch}/{REPORT}"
    options = f"{step.env.get('PYTEST_ADDOPTS', '')} --junitxml={report_file}".strip()
    result = sandbox.run(
        step.command,
        env={**step.env, "PYTEST_ADDOPTS": options},
        folder=step.folder,
        seconds=seconds,
    )
    report = sandbox.download(report_file)
    if report is None:
        return StepRun(number=step.number, step=step.label, result=result)
    sandbox.run(f"rm -f {report_file}")
    tests = read_junit(report)
    return StepRun(number=step.number, step=step.label, result=result, tests=tests)


def failed_tests(log: str) -> set[str]:
    """Read the names of failed tests from a pytest summary, written as in its report."""
    return {_name_in_report(test) for test in PYTEST_FAILURE.findall(log)}


def _name_in_report(test: str) -> str:
    file, *classes_and_name = test.split("::")
    module = file.removesuffix(".py").replace("/", ".")
    if not classes_and_name:
        return f"::{module}"
    *classes, name = classes_and_name
    return f"{'.'.join([module, *classes])}::{name.split('[')[0]}"
