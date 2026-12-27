"""Repeats a failed CI step in the sandbox, to see whether and how it fails."""

import time
from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel

from redtogreen.flow.job import StepRun, failed_tests, run_step
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.sandbox import Limits, Sandboxes, Sources

MAX_ATTEMPTS = 10
MAX_RERUN_SECONDS = 180


class Behavior(StrEnum):
    FAILS = "fails every time"
    FLAKY = "sometimes passes and sometimes fails"
    PASSES = "passes every time"


class Reproduction(BaseModel):
    setup: list[StepRun]
    attempts: list[StepRun]
    """Every run of the step that failed in CI."""
    later: list[StepRun]
    """The rest of the job, which CI never reached."""
    failed_tests: set[str]
    """The tests that failed in CI, if its log names them."""

    @property
    def behavior(self) -> Behavior:
        outcomes = {attempt.shows(self.failed_tests) for attempt in self.attempts}
        if len(outcomes) == 2:
            return Behavior.FLAKY
        return Behavior.FAILS if outcomes == {True} else Behavior.PASSES

    @property
    def too_slow(self) -> set[int]:
        """The other steps that didn't finish in time. Repeating them would only cost time."""
        return {run.number for run in [*self.setup, *self.later] if run.result.timed_out}

    @property
    def example(self) -> StepRun:
        """A failed attempt, or the last one if none failed."""
        failed = (attempt for attempt in self.attempts if attempt.shows(self.failed_tests))
        return next(failed, self.attempts[-1])


def reproduce(
    sandboxes: Sandboxes,
    sources: Sources,
    job: RunnableJob,
    failed: RunnableStep,
    log: str = "",
    limits: Limits | None = None,
    keep_downloads: bool = False,
) -> Reproduction:
    """Run a job up to its failed step, then repeat that step until its behavior is clear.

    Unchanged code that both passes and fails is flaky. A setup step that fails here but not in CI
    is not the end: the failed step may still show the same failure.
    """
    limits = limits or Limits()
    known_failures = failed_tests(log)
    with sandboxes.open(sources, python=job.python, limits=limits) as sandbox:

        def run_all(steps: list[RunnableStep]) -> list[StepRun]:
            return [run_step(sandbox, step, limits.command_seconds) for step in steps]

        commands = [step for step in job.steps if step.command is not None]
        setup = run_all([step for step in commands if step.number < failed.number])
        before = sandbox.run("git stash create").output.strip() or "HEAD"

        def attempt() -> StepRun:
            """Tools like pre-commit fail and repair the files, so the next run would pass."""
            run = run_step(sandbox, failed, limits.command_seconds)
            sandbox.run(f"git checkout --quiet {before} -- .")
            return run

        attempts = _repeat(attempt, known_failures)
        later = run_all([step for step in commands if step.number > failed.number])
        if keep_downloads and sources.downloads:
            sandbox.keep_downloads(sources.downloads)
    return Reproduction(setup=setup, attempts=attempts, later=later, failed_tests=known_failures)


def _repeat(run: Callable[[], StepRun], known_failures: set[str]) -> list[StepRun]:
    """Stop once both outcomes have happened, or when the attempts or the time run out."""
    attempts = [run()]
    deadline = time.monotonic() + MAX_RERUN_SECONDS
    while (
        len(attempts) < MAX_ATTEMPTS
        and len({attempt.shows(known_failures) for attempt in attempts}) < 2
        and time.monotonic() < deadline
    ):
        attempts.append(run())
    return attempts


def run_until(
    sandboxes: Sandboxes,
    sources: Sources,
    job: RunnableJob,
    last: RunnableStep,
    limits: Limits,
    keep_downloads: bool = False,
) -> StepRun:
    """Run a job up to and including one step, and return the run of that step."""
    with sandboxes.open(sources, python=job.python, limits=limits) as sandbox:
        for step in job.steps:
            if step.command is not None and step.number < last.number:
                run_step(sandbox, step, limits.command_seconds)
        run = run_step(sandbox, last, limits.command_seconds)
        if keep_downloads and sources.downloads:
            sandbox.keep_downloads(sources.downloads)
        return run
