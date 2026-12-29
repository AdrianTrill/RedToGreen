"""Tries a proposed patch in fresh sandboxes and decides whether it is acceptable."""

from collections.abc import Callable
from pathlib import Path

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.patch import check_patch
from redtogreen.checks.results import any_ran, broken_tests, missing_tests, reject_tests
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import StepRun, error_lines, run_step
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

    If the sandbox can't show a failure, this only makes sure that nothing else breaks.
    """
    verdict = check_patch(repo, patch)
    if verdict.rejections:
        return Verification(verdict=verdict)
    sources = with_hooks(repo, verdict.tree, cache)
    rejections: list[Rejection] = []
    checks: list[StepRun] = []
    broken: list[StepRun] = []
    still_failing: list[str] = []
    finished: list[tuple[RunnableJob, dict[int, StepRun]]] = []
    for problem in problems:
        if problem.reproduction is None:
            # The failed step can't run here, so there is nothing to compare this job with.
            continue
        runs = _run_job(sandboxes, sources, problem, limits())
        broken_here = _broken(problem, runs)
        if broken_here:
            # A lost connection must not count against the patch, so a step has to fail twice.
            runs = _run_job(sandboxes, sources, problem, limits())
            broken_here = _broken(problem, runs)
        check = runs[problem.step.number]
        broken += broken_here
        rejections += _judge_job(problem, check, broken_here, bool(sandbox_problem.strip()))
        if problem.can_be_tested:
            checks.append(check)
            still_failing += _still_failing(problem, runs)
        finished.append((problem.job, runs))
    suite = None if rejections else find_suite()
    suite_after = _run_suite(sandboxes, sources, suite, finished, limits()) if suite else None
    if suite and suite_after:
        changed = {file.path for file in repo.changed_files(verdict.tree)}
        rejections += _judge_suite(sandboxes, sources, suite, suite_after, limits(), changed)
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
    not_fixed = problem.can_be_tested and check.shows(known_failures)
    if excused and _ci_errors_are_gone(problem, check):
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


def _ci_errors_are_gone(problem: Problem, check: StepRun) -> bool:
    """Compare the errors that both CI and the sandbox reported before the patch.

    An error that only the sandbox reported has nothing to do with the failure in CI. Without a log
    from CI, there is nothing to compare, for example with the agent's own test for an issue.
    """
    if problem.reproduction is None:
        return False
    before = error_lines(problem.reproduction.example.result.output)
    errors = before & error_lines(problem.log)
    return bool(errors) and not errors & error_lines(check.result.output)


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


def _run_suite(
    sandboxes: Sandboxes,
    sources: Sources,
    suite: Suite,
    finished: list[tuple[RunnableJob, dict[int, StepRun]]],
    limits: Limits,
) -> StepRun | None:
    """Run the suite with the patch, unless a failed job already did. None if it takes too long.

    There has to be enough time to tell a slow run from one that never ends.
    """
    before = suite.before.result
    if before.timed_out:
        return None
    for job, runs in finished:
        if job == suite.job:
            return runs[suite.step.number]
    if 2 * before.seconds >= limits.command_seconds:
        return None
    return run_until(sandboxes, sources, suite.job, suite.step, limits)


def _judge_suite(
    sandboxes: Sandboxes,
    sources: Sources,
    suite: Suite,
    after: StepRun,
    limits: Limits,
    changed: set[str],
) -> list[Rejection]:
    """Compare every test with its result from before the patch, if there is one."""
    before = suite.before
    if before.tests is None or not any_ran(before.tests):
        works_no_more = before.result.passed and not after.result.passed
        return [Rejection(rule=Rule.TESTS_BROKEN, detail=after.step)] if works_no_more else []
    broken = broken_tests(before.tests, after.tests or {}, changed)
    missing = missing_tests(before.tests, after.tests or {})
    if broken or missing:
        # Tests and connections can be flaky, so the same has to happen twice.
        again = run_until(sandboxes, sources, suite.job, suite.step, limits).tests or {}
        broken &= broken_tests(before.tests, again, changed)
        missing &= missing_tests(before.tests, again)
    return [
        *reject_tests(Rule.TESTS_BROKEN, broken),
        *reject_tests(Rule.TESTS_MISSING, missing),
    ]
