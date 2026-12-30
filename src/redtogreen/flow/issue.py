"""Turns an issue into a failing test.

From then on the test is treated like a failed CI step: the same steps look for a fix and check it.
"""

from langchain_core.messages import AnyMessage, HumanMessage

from redtogreen.checks.models import Rejection, Rule
from redtogreen.checks.patch import check_patch
from redtogreen.checks.testfile import is_test_path
from redtogreen.flow import prompts
from redtogreen.flow.agent import work_on_test
from redtogreen.flow.budget import Meter
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import run_step
from redtogreen.flow.reproduce import Behavior, Reproduction, reproduce, run_until
from redtogreen.flow.services import Services, limits_for
from redtogreen.flow.state import (
    Category,
    Diagnosis,
    Outcome,
    Problem,
    State,
    TestProposal,
    Update,
)
from redtogreen.flow.workbench import Workbench
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits

MAX_TESTS = 3
TEST_STEP = 1_000


def write_test(state: State, services: Services, meter: Meter) -> Update:
    """Let the agent write a test, and check that it fails before anything is fixed."""
    if state.issue is None:
        raise RuntimeError("Only an issue needs a new test")
    if services.small_model:
        note = "The small model can only repair CI. For issues, name a larger model in .env."
        return {"outcome": Outcome.GAVE_UP, "note": note}
    meter.check()
    repo = services.repo(state)
    job = _prepared_job(services, repo)
    limits = limits_for(meter)
    sources = with_hooks(repo, repo.original_tree, services.cache)
    with services.sandboxes.open(sources, python=job.python, limits=limits) as sandbox:
        for step in job.steps:
            run_step(sandbox, step, limits.command_seconds)
        if sources.downloads:
            sandbox.keep_downloads(sources.downloads)
        earlier = state.test_proposal.patch if state.test_proposal else ""
        bench = Workbench(sandbox, meter, earlier, services.refuse)
        conversation: list[AnyMessage] = state.conversation or [
            HumanMessage(prompts.test_task(state.issue))
        ]
        proposal, conversation = work_on_test(services.model, meter, bench, conversation)
    problem, reason = _check(services, repo, job, proposal, meter)
    update: Update = {"test_proposal": proposal, "tests_tried": state.tests_tried + 1}
    if problem:
        # The agent goes on with what it has learned about the code.
        conversation = [*conversation, HumanMessage(prompts.solve_issue(problem))]
        found = {"problems": [problem], "test_patch": proposal.patch}
        return {**update, **found, "conversation": conversation}
    if state.tests_tried + 1 >= MAX_TESTS:
        note = f"I couldn't write a test that shows the problem. The last one: {reason}"
        return {**update, "outcome": Outcome.NOT_REPRODUCED, "note": note}
    return {**update, "conversation": [*conversation, HumanMessage(prompts.test_rejected(reason))]}


def _prepared_job(services: Services, repo: GitRepo) -> RunnableJob:
    """Take over the setup steps of the job that runs the project's tests in CI."""
    found = services.find_suite_step(repo)
    if found is None:
        return RunnableJob(
            id="issue", name="issue", python="3.12", runner="ubuntu-latest", steps=[]
        )
    job, suite = found
    setup = job.preparation(before=suite.number)
    return job.model_copy(update={"id": "issue", "name": "issue", "steps": setup})


def _check(
    services: Services, repo: GitRepo, job: RunnableJob, proposal: TestProposal, meter: Meter
) -> tuple[Problem | None, str]:
    """Return the failing test as a problem to fix, or the reason why it is no good."""
    verdict = check_patch(repo, proposal.patch)
    if verdict.rejections:
        return None, "; ".join(f"{item.rule} ({item.detail})" for item in verdict.rejections)
    others = [file.path for file in repo.changed_files(verdict.tree) if not is_test_path(file.path)]
    if others:
        return None, f"It changes files that are not tests: {', '.join(others)}"
    step = RunnableStep(number=TEST_STEP, label="Run the new test", command=proposal.command)
    with_test = job.model_copy(update={"steps": [*job.steps, step]})
    sources = with_hooks(repo, verdict.tree, services.cache)
    result = reproduce(services.sandboxes, sources, with_test, step, limits=limits_for(meter))
    failure = _why_not_failing(result)
    if failure:
        return None, failure
    diagnosis = Diagnosis(category=Category.CODE_BUG, cause=proposal.explanation)
    return Problem(job=with_test, step=step, reproduction=result, diagnosis=diagnosis), ""


def check_changed_test(
    services: Services, repo: GitRepo, problem: Problem, tree: str, limits: Limits
) -> list[Rejection]:
    """If the agent changed tests while fixing, make sure that they still show the problem.

    Otherwise it could repair its own broken test and leave the project as it is.
    """
    tests = {
        file.path: file.content for file in repo.changed_files(tree) if is_test_path(file.path)
    }
    if not tests:
        return []
    without_fix = with_hooks(repo, repo.replace(repo.original_tree, tests), services.cache)
    run = run_until(services.sandboxes, without_fix, problem.job, problem.step, limits)
    if not run.result.passed:
        return []
    detail = "with only your changes to test files, it passes already"
    return [Rejection(rule=Rule.TEST_PROVES_NOTHING, detail=detail)]


def _why_not_failing(result: Reproduction) -> str:
    if result.behavior is not Behavior.FAILS:
        return f"In a fresh sandbox, the test {result.behavior}, but it has to fail every time."
    tests = result.example.tests
    if not tests or not any(counts.ran and counts.failed for counts in tests.values()):
        output = result.example.result.output[-2_000:]
        return f"The command doesn't run a failing pytest test. It printed:\n{output}"
    return ""
