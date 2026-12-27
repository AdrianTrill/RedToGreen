"""Tries a proposed patch in fresh sandboxes and decides whether it is acceptable."""

from pathlib import Path

from docker import DockerClient

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.patch import check_patch
from redtogreen.checks.results import broken_tests, missing_tests, reject_tests
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import StepRun, run_step
from redtogreen.flow.reproduce import run_until
from redtogreen.flow.state import Problem, Suite, Verification
from redtogreen.github.workflow import RunnableJob
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, Sources, open_sandbox


def verify(
    client: DockerClient,
    repo: GitRepo,
    problems: list[Problem],
    suite: Suite | None,
    patch: str,
    limits: Limits,
    cache: Path,
) -> Verification:
    """Read the patch, then run every failed job again, then the full test suite."""
    verdict = check_patch(repo, patch)
    if verdict.rejections:
        return Verification(verdict=verdict)
    sources = with_hooks(repo, verdict.tree, cache)
    rejections: list[Rejection] = []
    checks: list[StepRun] = []
    broken: list[StepRun] = []
    still_failing: list[str] = []
    suite_after: StepRun | None = None
    for problem in problems:
        runs = _run_job(client, sources, problem.job, limits)
        check = runs[problem.step.number]
        checks.append(check)
        broken_here = _broken(problem, runs)
        broken += broken_here
        rejections += _judge_job(problem, runs, broken_here)
        still_failing += _still_failing(problem, runs)
        if suite and suite.job == problem.job:
            suite_after = runs[suite.step.number]
    if suite and not rejections:
        suite_after = suite_after or run_until(client, sources, suite.job, suite.step, limits)
        rejections += _judge_suite(client, sources, suite, suite_after, limits)
    return Verification(
        verdict=verdict.model_copy(update={"rejections": rejections}),
        checks=checks,
        broken=broken,
        suite=suite_after,
        still_failing=still_failing,
    )


def _run_job(
    client: DockerClient, sources: Sources, job: RunnableJob, limits: Limits
) -> dict[int, StepRun]:
    with open_sandbox(client, sources, python=job.python, limits=limits) as sandbox:
        return {
            step.number: run_step(sandbox, step, limits.command_seconds)
            for step in job.steps
            if step.command is not None
        }


def _judge_job(
    problem: Problem, runs: dict[int, StepRun], broken: list[StepRun]
) -> list[Rejection]:
    """Require that the failed step works, and that every step still works that worked before."""
    name = f"{problem.job.id}: {problem.step.label}"
    known_failures = problem.reproduction.failed_tests if problem.reproduction else set()
    not_fixed = runs[problem.step.number].shows(known_failures)
    return [
        *([Rejection(rule=Rule.NOT_FIXED, detail=name)] if not_fixed else []),
        *(
            Rejection(rule=Rule.STEP_BROKEN, detail=f"{problem.job.id}: {run.step}")
            for run in broken
        ),
    ]


def _broken(problem: Problem, runs: dict[int, StepRun]) -> list[StepRun]:
    before = problem.reproduction
    if before is None:
        return []
    worked = {run.step for run in [*before.setup, *before.later] if run.result.passed}
    return [
        run
        for run in runs.values()
        if run.step in worked and run.step != problem.step.label and not run.result.passed
    ]


def _still_failing(problem: Problem, runs: dict[int, StepRun]) -> list[str]:
    before = problem.reproduction
    failed_before = {run.step for run in before.later if not run.result.passed} if before else set()
    return [
        f"{problem.job.id}: {run.step}"
        for run in runs.values()
        if run.step in failed_before and not run.result.passed
    ]


def _judge_suite(
    client: DockerClient, sources: Sources, suite: Suite, after: StepRun, limits: Limits
) -> list[Rejection]:
    """Compare every test with its result from before the patch."""
    before = suite.before
    if before.tests is None:
        broken = before.result.passed and not after.result.passed
        return [Rejection(rule=Rule.TESTS_BROKEN, detail=after.step)] if broken else []
    if after.tests is None:
        return [Rejection(rule=Rule.TESTS_MISSING, detail=f"{after.step} runs no tests")]
    broken_now = broken_tests(before.tests, after.tests)
    if broken_now:
        # A flaky test must not count against the patch, so it has to fail twice.
        again = run_until(client, sources, suite.job, suite.step, limits)
        broken_now &= broken_tests(before.tests, again.tests or {})
    return [
        *reject_tests(Rule.TESTS_BROKEN, broken_now),
        *reject_tests(Rule.TESTS_MISSING, missing_tests(before.tests, after.tests)),
    ]
