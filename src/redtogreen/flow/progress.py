"""Describes a finished step in one line, for the server's log.

Only in RedToGreen's own words. Text from a project could be misleading or private.
"""

from redtogreen.flow.state import State


def describe(step: str, state: State) -> str:
    """Say what a step found out. `state` is the state after it."""
    describe_step = STEPS.get(step)
    return f"{step}: {describe_step(state)}" if describe_step else step


def _reproduced(state: State) -> str:
    behaviors = [
        f"{problem.job.id} {problem.reproduction.behavior}"
        for problem in state.problems
        if problem.reproduction
    ]
    return ", ".join(behaviors) or "nothing can be repeated here"


def _classified(state: State) -> str:
    return ", ".join(problem.diagnosis.category for problem in state.problems if problem.diagnosis)


def _tested(state: State) -> str:
    return "the new test fails, as it should" if state.test_patch else "the new test can't be used"


def _fixed(state: State) -> str:
    lines = state.proposal.patch.splitlines() if state.proposal else []
    changed = sum(line[:1] in {"+", "-"} and line[:3] not in {"+++", "---"} for line in lines)
    return f"{changed} changed lines, {state.spent.model_calls} model calls so far"


def _verified(state: State) -> str:
    rejections = state.verification.verdict.rejections if state.verification else []
    reasons = dict.fromkeys(rejection.rule for rejection in rejections)
    if reasons:
        return f"rejected, {' and '.join(reasons)}"
    return "nothing breaks, but only CI can test it" if state.untested else "every check passes"


def _reviewed(state: State) -> str:
    if state.outcome is None:
        return "has concerns, so the agent may improve the fix"
    if state.review is None:
        return "no opinion"
    return "nothing wrong" if state.review.can_be_merged else "still has concerns"


def _published(state: State) -> str:
    return f"pull request #{state.pull_request.number}" if state.pull_request else "nothing"


STEPS = {
    "reproduce": _reproduced,
    "classify": _classified,
    "write_test": _tested,
    "fix": _fixed,
    "verify": _verified,
    "review": _reviewed,
    "publish": _published,
}
