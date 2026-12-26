"""Writes the text that people read: a pull request, or a comment if there is no fix."""

from redtogreen.checks.models import TestEdit
from redtogreen.flow.job import StepRun
from redtogreen.flow.markdown import code_block, details, prose
from redtogreen.flow.state import Outcome, State
from redtogreen.flow.text import clean_log, excerpt

MAX_LOG = 4_000
MAX_EDIT = 1_500

NO_FIX = {
    Outcome.REPORTED: "I didn't change anything, because I don't fix this kind of failure.",
    Outcome.NOT_REPRODUCED: (
        "I didn't change anything. This failure doesn't happen in my sandbox, so I couldn't check "
        "a fix."
    ),
    Outcome.SUGGESTED: "A fix would have to change a workflow file, which I'm not allowed to do.",
    Outcome.GAVE_UP: "I didn't find a fix that passes all checks.",
    Outcome.CAPPED: "I stopped before finding a fix, because I reached a limit.",
}


def write_report(state: State) -> str:
    parts = [NO_FIX[state.outcome]] if state.outcome in NO_FIX else []
    if state.note:
        parts.append(state.note)
    if state.diagnosis:
        category = str(state.diagnosis.category)
        parts += [f"## Cause: {category}", prose(state.diagnosis.cause)]
    parts += _proposal(state)
    parts += _logs(state)
    spent = state.spent
    parts.append(
        f"---\n{spent.model_calls} model calls, ${spent.cost_usd:.3f}, "
        f"{spent.seconds / 60:.1f} minutes. I can be wrong, so please review this before you merge."
    )
    return "\n\n".join(parts)


def _proposal(state: State) -> list[str]:
    parts: list[str] = []
    if state.proposal and state.outcome is Outcome.SUGGESTED:
        parts += ["## Suggested workflow change", prose(state.proposal.workflow_suggestion)]
    if state.proposal and state.outcome is Outcome.FIXED:
        parts += ["## Fix", prose(state.proposal.explanation)]
    if state.verification and state.outcome is Outcome.FIXED:
        edits = state.verification.verdict.test_edits
        if edits:
            parts.append("## Please check: existing tests were changed")
            parts += [_test_edit(edit) for edit in edits]
        if state.verification.still_failing:
            steps = "\n".join(f"- `{step}`" for step in state.verification.still_failing)
            parts.append(f"## Still failing in the sandbox\n\nCI may fail here next:\n\n{steps}")
    if state.verification and state.outcome is Outcome.GAVE_UP:
        reasons = "\n".join(
            f"- {item.rule}: {prose(item.detail)}" for item in state.verification.verdict.rejections
        )
        parts += ["## Why the last patch was rejected", reasons]
    return parts


def _test_edit(edit: TestEdit) -> str:
    where = f"`{edit.file}`" + (f", `{edit.test}`" if edit.test else "")
    removed = [f"-{line}" for line in edit.before.splitlines()]
    added = [f"+{line}" for line in edit.after.splitlines()]
    return f"{where}\n\n{code_block(excerpt('\n'.join([*removed, *added]), MAX_EDIT), 'diff')}"


def _logs(state: State) -> list[str]:
    if not state.reproduction:
        return []
    before, suite_before = state.reproduction.example, state.reproduction.suite
    parts = ["## Before", _log(before, f"In the sandbox, this step {state.reproduction.behavior}")]
    check = state.verification.check if state.verification else None
    if check and state.verification:
        parts += ["## After", _log(check, "Passed" if check.result.passed else "Failed")]
        parts.append(_test_counts(suite_before, state.verification.suite))
    return [part for part in parts if part]


def _log(run: StepRun, summary: str) -> str:
    text = excerpt(clean_log(run.result.output), MAX_LOG)
    return details(f"{summary}: {prose(run.step)}", code_block(f"$ {run.result.command}\n{text}"))


def _test_counts(before: StepRun | None, after: StepRun | None) -> str:
    if not (before and before.tests and after and after.tests):
        return ""
    failed_before, failed_after = (
        sum(counts.failed for counts in run.values()) for run in (before.tests, after.tests)
    )
    ran = sum(counts.ran for counts in after.tests.values())
    return f"Tests: {ran} ran and {failed_after} failed. Before the fix, {failed_before} failed."
