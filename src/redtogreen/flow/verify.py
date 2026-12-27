"""Tries a proposed patch in fresh sandboxes and decides whether it is acceptable."""

from collections.abc import Callable
from pathlib import Path

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.patch import check_patch
from redtogreen.checks.results import any_ran, broken_tests, missing_tests, reject_tests
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import StepRun, run_step
from redtogreen.flow.reproduce import run_until
from redtogreen.flow.state import Problem, Suite, Verification
from redtogreen.github.workflow import RunnableJob
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, Sandboxes, Sources

MAX_NAMES = 10


def verify(
    sandboxes: Sandboxes,
    repo: GitRepo,
    problems: list[Problem],
    find_suite: Callable[[], Suite | None],
    patch: str,
    limits: Callable[[], Limits],
    cache: Path,
    sandbox_problem: str = "",
) -> Verification:
    """Read the patch, then run every failed job again, then the full test suite.

    `find_suite` runs the suite without the patch. That can take long, so it is only called for a
    patch that has passed everything else. `limits` tells how much time is left.
    `sandbox_problem` is what the agent says about a step that can't pass here.
    """
    verdict = check_patch(repo, patch)
    if verdict.rejections:
        return Verification(verdict=verdict)
    sources = with_hooks(repo, verdict.tree, cache)
    rejections: list[Rejection] = []
    checks: list[StepRun] = []
    broken: list[StepRun] = []
    still_failing: list[str] = []
    suite_after: StepRun | None = None
    finished: list[tuple[RunnableJob, dict[int, StepRun]]] = []
    for problem in problems:
        runs = _run_job(sandboxes, sources, problem, limits())
        check = runs[problem.step.number]
        checks.append(check)
        broken_here = _broken(problem, runs)
        broken += broken_here
        rejections += _judge_job(problem, check, broken_here, bool(sandbox_problem.strip()))
        still_failing += _still_failing(problem, runs)
        finished.append((problem.job, runs))
    suite = None if rejections else find_suite()
    if suite and _can_be_compared(suite, limits()):
        same_job = [runs[suite.step.number] for job, runs in finished if job == suite.job]
        suite_after = (
            same_job[0]
            if same_job
            else run_until(sandboxes, sources, suite.job, suite.step, limits())
        )
        rejections += _judge_suite(sandboxes, sources, suite, suite_after, limits())
    return Verification(
        verdict=verdict.model_copy(update={"rejections": rejections}),
        checks=checks,
        broken=broken,
        suite=suite_after,
        still_failing=still_failing,
    )


def _run_job(
    sandboxes: Sandboxes, sources: Sources, problem: Problem, limits: Limits
) -> dict[int, StepRun]:
    too_slow = problem.reproduction.too_slow if problem.reproduction else set()
    with sandboxes.open(sources, python=problem.job.python, limits=limits) as sandbox:
        return {
            step.number: run_step(sandbox, step, limits.command_seconds)
            for step in problem.job.steps
            if step.command is not None and step.number not in too_slow
        }


def _judge_job(
    problem: Problem, check: StepRun, broken: list[StepRun], excused: bool
) -> list[Rejection]:
    """Require that the failed step works, and that every step still works that worked before."""
    before = problem.reproduction
    known_failures = before.failed_tests if before else set()
    not_fixed = check.shows(known_failures)
    if excused and before and not known_failures and check.fails_differently_from(before.example):
        not_fixed = False
    tests = ", ".join(check.not_fixed(known_failures)[:MAX_NAMES])
    name = f"{problem.job.id}: {problem.step.label}" + (f" ({tests})" if tests else "")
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
    worked = {run.number for run in [*before.setup, *before.later] if run.result.passed}
    return [run for run in runs.values() if run.number in worked and not run.result.passed]


def _still_failing(problem: Problem, runs: dict[int, StepRun]) -> list[str]:
    before = problem.reproduction
    later = before.later if before else []
    failed_before = {problem.step.number, *(run.number for run in later if not run.result.passed)}
    return [
        f"{problem.job.id}: {run.step}"
        for run in runs.values()
        if run.number in failed_before and not run.result.passed
    ]


def _can_be_compared(suite: Suite, limits: Limits) -> bool:
    """Only start the suite if there is time to tell a slow run from one that never ends."""
    before = suite.before.result
    return not before.timed_out and 2 * before.seconds < limits.command_seconds


def _judge_suite(
    sandboxes: Sandboxes, sources: Sources, suite: Suite, after: StepRun, limits: Limits
) -> list[Rejection]:
    """Compare every test with its result from before the patch, if there is one."""
    before = suite.before
    if before.tests is None or not any_ran(before.tests):
        broken = before.result.passed and not after.result.passed
        return [Rejection(rule=Rule.TESTS_BROKEN, detail=after.step)] if broken else []
    if after.tests is None:
        return [Rejection(rule=Rule.TESTS_MISSING, detail=f"{after.step} runs no tests")]
    broken_now = broken_tests(before.tests, after.tests)
    if broken_now:
        # A flaky test must not count against the patch, so it has to fail twice.
        again = run_until(sandboxes, sources, suite.job, suite.step, limits)
        broken_now &= broken_tests(before.tests, again.tests or {})
    return [
        *reject_tests(Rule.TESTS_BROKEN, broken_now),
        *reject_tests(Rule.TESTS_MISSING, missing_tests(before.tests, after.tests)),
    ]
