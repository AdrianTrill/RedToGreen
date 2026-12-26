"""Tries a proposed patch in a fresh sandbox and decides whether it is acceptable."""

from collections.abc import Callable

from docker import DockerClient

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.patch import check_patch
from redtogreen.checks.results import broken_tests, missing_tests, reject_tests
from redtogreen.flow.job import StepRun, run_step
from redtogreen.flow.reproduce import Reproduction, run_suite
from redtogreen.flow.state import Failure, Verification
from redtogreen.github.workflow import Workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, open_sandbox


def verify(
    client: DockerClient,
    repo: GitRepo,
    workflow: Workflow,
    failure: Failure,
    before: Reproduction,
    patch: str,
    limits: Limits,
) -> Verification:
    """Read the patch, then run the failed job, then the full test suite."""
    verdict = check_patch(repo, patch)
    if verdict.rejections:
        return Verification(verdict=verdict)
    project = repo.archive(verdict.tree)
    job = workflow.jobs[failure.job]
    with open_sandbox(client, project, python=job.python, limits=limits) as sandbox:
        runs = [
            run_step(sandbox, workflow, job, step, limits.command_seconds)
            for step in job.steps
            if step.run
        ]
    check = next(run for run in runs if run.step == failure.step)
    failing = {run.step for run in runs if not run.result.passed}
    failed_before = {run.step for run in [*before.setup, *before.later] if not run.result.passed}
    rejections = [
        Rejection(rule=Rule.STEP_BROKEN, detail=step)
        for step in sorted(failing - failed_before - {failure.step})
    ]
    suite = None
    if check.shows(before.failed_tests):
        rejections.append(Rejection(rule=Rule.NOT_FIXED, detail=failure.step))
    else:

        def run_all_tests(finished: list[StepRun]) -> StepRun | None:
            return run_suite(client, project, workflow, failure.job, finished, limits)

        suite = run_all_tests(runs)
        rejections += _compare_suites(before.suite, suite, again=lambda: run_all_tests([]))
    return Verification(
        verdict=verdict.model_copy(update={"rejections": rejections}),
        check=check,
        suite=suite,
        still_failing=sorted(failing & {run.step for run in before.later}),
    )


def _compare_suites(
    before: StepRun | None, after: StepRun | None, again: Callable[[], StepRun | None]
) -> list[Rejection]:
    """Compare every test with its result from before the patch."""
    if before is None or after is None:
        return []
    if before.tests is None:
        broken = before.result.passed and not after.result.passed
        return [Rejection(rule=Rule.TESTS_BROKEN, detail=after.step)] if broken else []
    if after.tests is None:
        return [Rejection(rule=Rule.TESTS_MISSING, detail=f"{after.step} runs no tests")]
    broken_now = broken_tests(before.tests, after.tests)
    if broken_now:
        # A flaky test must not count against the patch, so it has to fail twice.
        second = again()
        if second and second.tests is not None:
            broken_now &= broken_tests(before.tests, second.tests)
    missing = missing_tests(before.tests, after.tests)
    return [
        *reject_tests(Rule.TESTS_BROKEN, broken_now),
        *reject_tests(Rule.TESTS_MISSING, missing),
    ]
