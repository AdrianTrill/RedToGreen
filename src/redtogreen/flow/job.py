"""Runs the steps of a workflow job in the sandbox and collects the test results."""

import re

from pydantic import BaseModel

from redtogreen.checks.results import TestResults, read_junit
from redtogreen.github.workflow import RunnableStep
from redtogreen.sandbox import CommandResult, Sandbox

REPORT = "report.xml"
PYTEST_FAILURE = re.compile(r"^(?:FAILED|ERROR) (\S+?\.py(?:::\S+)?)", re.MULTILINE)


class StepRun(BaseModel):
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
        if not failed_tests or self.tests is None or not failed_tests <= self.tests.keys():
            return True
        return any(self.tests[test].failed for test in failed_tests)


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
        return StepRun(step=step.label, result=result)
    sandbox.run(f"rm -f {report_file}")
    return StepRun(step=step.label, result=result, tests=read_junit(report))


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
