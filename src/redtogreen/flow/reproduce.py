"""Repeats a failed CI step in the sandbox, to see whether and how it fails."""

import time
from collections.abc import Callable
from enum import StrEnum

from docker import DockerClient
from pydantic import BaseModel

from redtogreen.flow.job import StepRun, failed_tests, run_step
from redtogreen.github.workflow import Workflow
from redtogreen.sandbox import Limits, open_sandbox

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
    suite: StepRun | None
    """The full test suite, or None if the workflow has none."""
    failed_tests: set[str]
    """The tests that failed in CI, if its log names them."""

    @property
    def behavior(self) -> Behavior:
        outcomes = {attempt.shows(self.failed_tests) for attempt in self.attempts}
        if len(outcomes) == 2:
            return Behavior.FLAKY
        return Behavior.FAILS if outcomes == {True} else Behavior.PASSES

    @property
    def example(self) -> StepRun:
        """A failed attempt, or the last one if none failed."""
        failed = (attempt for attempt in self.attempts if attempt.shows(self.failed_tests))
        return next(failed, self.attempts[-1])


def reproduce(
    client: DockerClient,
    project: bytes,
    workflow: Workflow,
    job_id: str,
    failed_step: str,
    log: str = "",
    limits: Limits | None = None,
) -> Reproduction:
    """Run a job up to its failed step, then repeat that step until its behavior is clear.

    Unchanged code that both passes and fails is flaky. A setup step that fails here but not in CI
    is not the end: the failed step may still show the same failure.
    """
    limits = limits or Limits()
    job = workflow.jobs[job_id]
    position = [step.label for step in job.steps].index(failed_step)
    known_failures = failed_tests(log)
    with open_sandbox(client, project, python=job.python, limits=limits) as sandbox:
        runs = [
            run_step(sandbox, workflow, job, step, limits.command_seconds)
            for step in job.steps[:position]
            if step.run
        ]
        attempts = _repeat(
            lambda: run_step(sandbox, workflow, job, job.steps[position], limits.command_seconds),
            known_failures,
        )
        later = [
            run_step(sandbox, workflow, job, step, limits.command_seconds)
            for step in job.steps[position + 1 :]
            if step.run
        ]
    suite = run_suite(client, project, workflow, job_id, [*runs, attempts[0], *later], limits)
    return Reproduction(
        setup=runs, attempts=attempts, later=later, suite=suite, failed_tests=known_failures
    )


def run_suite(
    client: DockerClient,
    project: bytes,
    workflow: Workflow,
    job_id: str,
    finished: list[StepRun],
    limits: Limits,
) -> StepRun | None:
    """Return the run of the full test suite, starting its job if it isn't finished yet."""
    location = workflow.find_test_step(job_id)
    if location is None:
        return None
    suite_job, suite_step = location
    for run in finished:
        if (job_id, run.step) == location:
            return run
    job = workflow.jobs[suite_job]
    with open_sandbox(client, project, python=job.python, limits=limits) as sandbox:
        for step in job.steps:
            if step.run:
                run = run_step(sandbox, workflow, job, step, limits.command_seconds)
                if step.label == suite_step:
                    return run
    return None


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
