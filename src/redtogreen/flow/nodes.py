"""The steps of a run. Each one reads the state and returns what changed."""

from langchain_core.messages import HumanMessage
from langgraph.types import interrupt

from redtogreen.flow import classify as classification
from redtogreen.flow import prompts, small
from redtogreen.flow import verify as verification
from redtogreen.flow.agent import work_on_fix
from redtogreen.flow.budget import CapReachedError, Meter
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.issue import check_changed_test
from redtogreen.flow.job import run_step
from redtogreen.flow.reproduce import reproduce as reproduce_step
from redtogreen.flow.reproduce import run_until
from redtogreen.flow.review import review as look_again
from redtogreen.flow.services import Publisher, Services, limits_for
from redtogreen.flow.state import (
    NOTHING_TO_FIX,
    Accepted,
    CiResult,
    Outcome,
    Problem,
    Proposal,
    State,
    Suite,
    Update,
)
from redtogreen.flow.workbench import Workbench
from redtogreen.sandbox import SandboxStoppedError

MAX_PROPOSALS = 3


def reproduce(state: State, services: Services, meter: Meter) -> Update:
    if not state.problems:
        return {"outcome": Outcome.NOT_REPRODUCED}
    repo = services.repo(state)
    sources = with_hooks(repo, repo.original_tree, services.cache)
    problems: list[Problem] = []
    for problem in state.problems:
        meter.check_time()
        if problem.step.command is not None:
            result = reproduce_step(
                services.sandboxes,
                sources,
                problem.job,
                problem.step,
                problem.log,
                limits_for(meter),
                keep_downloads=True,
            )
            problem = problem.model_copy(update={"reproduction": result})
        problems.append(problem)
    return {"problems": problems}


def classify(state: State, services: Services, meter: Meter) -> Update:
    problems: list[Problem] = []
    for problem in state.problems:
        if services.small_model:
            diagnosis = small.diagnose(problem)
        else:
            diagnosis = classification.classify(services.model, meter, problem)
        problems.append(problem.model_copy(update={"diagnosis": diagnosis}))
    if any(problem.can_be_fixed for problem in problems):
        return {"problems": problems}
    reported = any(
        problem.diagnosis and problem.diagnosis.category in NOTHING_TO_FIX for problem in problems
    )
    outcome = Outcome.REPORTED if reported else Outcome.NOT_REPRODUCED
    return {"problems": problems, "outcome": outcome}


def fix(state: State, services: Services, meter: Meter) -> Update:
    meter.check()
    if services.small_model:
        found = small.find_fix(state, services, meter)
        return {"proposal": found, "proposals": state.proposals + 1}
    limits = limits_for(meter)
    repo = services.repo(state)
    sources = with_hooks(repo, repo.original_tree, services.cache)
    python = state.fixable[0].job.python
    task = prompts.fix_task(state.fixable)
    with services.sandboxes.open(sources, python=python, limits=limits) as sandbox:
        for problem in state.fixable:
            for step in problem.job.preparation(before=problem.step.number):
                run_step(sandbox, step, limits.command_seconds)
        earlier = state.proposal.patch if state.proposal else ""
        bench = Workbench(sandbox, meter, earlier, services.refuse)
        for problem in state.fixable if earlier else []:
            # It may be the installation that failed. Then the agent needs what it installs now.
            if problem.step.command is not None and not problem.step.runs_tests:
                run_step(sandbox, problem.step, limits.command_seconds)
        proposal, conversation = work_on_fix(
            services.model, meter, bench, state.conversation or [HumanMessage(task)]
        )
    update: Update = {
        "proposal": proposal,
        "conversation": conversation,
        "proposals": state.proposals + 1,
    }
    if not proposal.patch.strip() and proposal.workflow_suggestion.strip():
        update["outcome"] = Outcome.SUGGESTED
    return update


def verify(state: State, services: Services, meter: Meter) -> Update:
    suite = state.suite

    def find_suite() -> Suite | None:
        nonlocal suite
        suite = suite or measure_suite(state, services, meter)
        return suite

    proposal = state.proposal or Proposal(patch="", explanation="")
    if state.accepted and proposal.patch == state.accepted.proposal.patch:
        return {**keep_accepted(state.accepted), "proposal": proposal}
    result = verification.verify(
        services.sandboxes,
        services.repo(state),
        state.fixable,
        find_suite,
        proposal.patch,
        lambda: limits_for(meter),
        services.cache,
        proposal.sandbox_problem,
    )
    if state.issue and not result.verdict.rejections:
        found = check_changed_test(
            services, services.repo(state), state.fixable[0], result.verdict.tree, limits_for(meter)
        )
        result.verdict = result.verdict.model_copy(update={"rejections": found})
    update: Update = {"verification": result, "suite": suite}
    if not result.verdict.rejections:
        update["outcome"] = Outcome.FIXED
    elif state.proposals >= MAX_PROPOSALS:
        update["outcome"] = Outcome.GAVE_UP
        update["note"] = f"None of its {state.proposals} patches passed the checks."
    else:
        answer = HumanMessage(prompts.rejection(result))
        update["conversation"] = [*state.conversation, answer]
    return update


def review(state: State, services: Services, meter: Meter) -> Update:
    """Ask for a second opinion. The agent may improve its fix once because of it.

    The fix has passed every check already. So if there is no opinion, it is published anyway.
    """
    unchanged = state.accepted and state.verification == state.accepted.verification
    if unchanged or services.small_model:
        return {}
    try:
        opinion = look_again(state, services, meter)
    except (CapReachedError, SandboxStoppedError):
        opinion = None
    if opinion is None or opinion.can_be_merged or state.accepted:
        return {"review": opinion}
    return {
        "accepted": Accepted(
            proposal=state.proposal, verification=state.verification, review=opinion
        ),
        "outcome": None,
        "conversation": [*state.conversation, HumanMessage(prompts.concerns(opinion))],
    }


def keep_accepted(accepted: Accepted) -> Update:
    """Go back to the fix that passed every check, because the agent couldn't improve it."""
    return {
        "proposal": accepted.proposal,
        "verification": accepted.verification,
        "review": accepted.review,
        "outcome": Outcome.FIXED,
        "note": "",
    }


def measure_suite(state: State, services: Services, meter: Meter) -> Suite | None:
    """Run the full test suite without any change, unless a failed job already did."""
    repo = services.repo(state)
    found = services.find_suite_step(repo, [problem.job for problem in state.problems])
    if found is None:
        return None
    job, step = found
    done = (problem.reproduction for problem in state.problems if problem.job == job)
    reproduction = next(done, None)
    if reproduction:
        runs = [*reproduction.setup, reproduction.example, *reproduction.later]
        before = next(run for run in runs if run.number == step.number)
    else:
        meter.check_time()
        sources = with_hooks(repo, repo.original_tree, services.cache)
        limits = limits_for(meter)
        before = run_until(services.sandboxes, sources, job, step, limits, keep_downloads=True)
    return Suite(job=job, step=step, before=before)


def publish(state: State, services: Services, meter: Meter) -> Update:
    return {"pull_request": _publisher(services).publish(state), "accepted": None}


def wait_for_ci(state: State, services: Services, meter: Meter) -> Update:
    """Pause the run. The server continues it when CI has finished on the pull request."""
    result = CiResult.model_validate(interrupt("Waiting for CI on the pull request"))
    if result.status == "passed":
        return {"note": "CI passed."}
    if result.status == "missing":
        return {"note": "CI didn't run on this pull request."}
    if state.ci_failures or services.small_model:
        tried = "still fails after a second attempt" if state.ci_failures else "fails with this fix"
        return {
            "outcome": Outcome.GAVE_UP,
            "note": f"CI {tried}, so a person has to take over.",
        }
    answer = HumanMessage(prompts.ci_failed(result.logs))
    return {
        "outcome": None,
        "ci_failures": 1,
        "proposals": 0,
        "conversation": [*state.conversation, answer],
    }


def comment(state: State, services: Services, meter: Meter) -> Update:
    _publisher(services).comment(state)
    return {}


def _publisher(services: Services) -> Publisher:
    if services.publisher is None:
        raise RuntimeError("This run has no access to GitHub")
    return services.publisher
