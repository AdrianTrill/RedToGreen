"""Repeats a failed CI step in the sandbox, to see whether and how it fails."""

import time
from enum import StrEnum

from pydantic import BaseModel

from redtogreen.github.workflow import Job, Step, Workflow
from redtogreen.sandbox import CommandResult, Sandbox

MAX_ATTEMPTS = 10
MAX_RERUN_SECONDS = 180


class Behavior(StrEnum):
    FAILS = "fails every time"
    FLAKY = "sometimes passes and sometimes fails"
    PASSES = "passes every time"


class Reproduction(BaseModel):
    """The steps that ran first, then every attempt at the step that failed in CI."""

    setup: list[CommandResult]
    attempts: list[CommandResult]

    @property
    def behavior(self) -> Behavior:
        outcomes = {attempt.passed for attempt in self.attempts}
        if len(outcomes) == 2:
            return Behavior.FLAKY
        return Behavior.PASSES if outcomes == {True} else Behavior.FAILS


class SetupFailedError(Exception):
    """A step that passed in CI failed in the sandbox, so the failure can't be reproduced."""

    def __init__(self, result: CommandResult) -> None:
        super().__init__(f"`{result.command}` failed in the sandbox:\n{result.output}")
        self.result = result


def reproduce(sandbox: Sandbox, workflow: Workflow, job_id: str, failed_step: str) -> Reproduction:
    """Run a job up to its failed step, then repeat that step until its behavior is clear.

    Unchanged code that both passes and fails is flaky. The repeats stop as soon as both have
    happened, or when the attempts or the time run out.
    """
    job = workflow.jobs[job_id]
    position = [step.label for step in job.steps].index(failed_step)
    setup: list[CommandResult] = []
    for step in job.steps[:position]:
        if step.run is None:
            continue
        result = _run(sandbox, workflow, job, step)
        if not result.passed:
            raise SetupFailedError(result)
        setup.append(result)

    attempts: list[CommandResult] = []
    deadline = time.monotonic() + MAX_RERUN_SECONDS
    while len(attempts) < MAX_ATTEMPTS and len({attempt.passed for attempt in attempts}) < 2:
        if attempts and time.monotonic() > deadline:
            break
        attempts.append(_run(sandbox, workflow, job, job.steps[position]))
    return Reproduction(setup=setup, attempts=attempts)


def _run(sandbox: Sandbox, workflow: Workflow, job: Job, step: Step) -> CommandResult:
    if step.run is None:
        raise ValueError(f"{step.label} is an action, not a command, so it can't run here")
    env = {**workflow.env, **job.env, **step.env}
    return sandbox.run(
        step.run,
        env={name: str(value) for name, value in env.items()},
        folder=f"/workspace/{step.folder or ''}",
    )
