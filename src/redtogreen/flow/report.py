"""Writes the text that people read: a pull request, or a comment if there is no fix."""

from redtogreen.checks.models import TestEdit
from redtogreen.flow.job import StepRun
from redtogreen.flow.markdown import code_block, details, prose
from redtogreen.flow.state import Outcome, Problem, State
from redtogreen.flow.text import excerpt
from redtogreen.github.logs import clean_log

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


def write_title(state: State) -> str:
    """Name the issue or the failed steps, for example "Fix failing CI: Run pytest"."""
    if state.issue:
        return f"Fix #{state.issue.number}: {excerpt(prose(state.issue.title), 80)}"
    steps = dict.fromkeys(problem.step.label for problem in state.fixable)
    return f"Fix failing CI: {excerpt(', '.join(steps), 80)}"


def write_report(state: State) -> str:
    parts = [NO_FIX[state.outcome]] if state.outcome in NO_FIX else []
    if state.issue and state.outcome is Outcome.FIXED:
        parts.append(f"Closes #{state.issue.number}")
    if state.note:
        parts.append(state.note)
    for problem in state.problems:
        if problem.diagnosis:
            where = f" ({problem.job.id})" if len(state.problems) > 1 else ""
            parts.append(f"## Cause{where}: {problem.diagnosis.category}")
            parts.append(prose(problem.diagnosis.cause))
    parts += _proposal(state)
    checks = iter(state.verification.checks if state.verification else [])
    for problem in state.problems:
        parts += _logs(problem, after=next(checks, None) if problem.can_be_fixed else None)
    parts.append(_test_counts(state))
    spent = state.spent
    calls = f"{spent.model_calls} model call{'' if spent.model_calls == 1 else 's'}"
    advice = "review this before you merge" if state.outcome is Outcome.FIXED else "check this"
    parts.append(
        f"---\n{calls}, ${spent.cost_usd:.3f}, {spent.seconds / 60:.1f} minutes. "
        f"I can be wrong, so please {advice}."
    )
    return "\n\n".join(part for part in parts if part)


def _proposal(state: State) -> list[str]:
    parts: list[str] = []
    if state.proposal and state.outcome is Outcome.SUGGESTED:
        parts += ["## Suggested workflow change", prose(state.proposal.workflow_suggestion)]
    if state.test_patch:
        parts.append("## New test")
        fixed = state.outcome is Outcome.FIXED
        # In a pull request, the final test is among the changed files.
        parts.append("It fails without the fix." if fixed else code_block(state.test_patch, "diff"))
    if state.proposal and state.outcome is Outcome.FIXED:
        parts += ["## Fix", prose(state.proposal.explanation)]
        parts += _left_out(state.problems)
    if state.verification and state.outcome is Outcome.FIXED:
        edits = state.verification.verdict.test_edits
        if edits:
            parts.append("## Please check: existing tests were changed")
            parts += [_test_edit(edit) for edit in edits]
        if state.verification.still_failing:
            steps = "\n".join(f"- `{step}`" for step in state.verification.still_failing)
            parts.append(f"## Still failing in the sandbox\n\nCI may fail here next:\n\n{steps}")
            parts.append(prose(state.proposal.sandbox_problem) if state.proposal else "")
    if state.verification and state.outcome is Outcome.GAVE_UP:
        reasons = "\n".join(
            f"- {item.rule}: {prose(item.detail)}" for item in state.verification.verdict.rejections
        )
        if reasons:
            parts += ["## Why the last patch was rejected", reasons]
    return parts


def _left_out(problems: list[Problem]) -> list[str]:
    left_out = [f"- `{problem.job.id}`" for problem in problems if not problem.can_be_fixed]
    if not left_out:
        return []
    return ["These failed jobs are not fixed, because I can't repair or repeat them:", *left_out]


def _test_edit(edit: TestEdit) -> str:
    where = f"`{edit.file}`" + (f", `{edit.test}`" if edit.test else "")
    removed = [f"-{line}" for line in edit.before.splitlines()]
    added = [f"+{line}" for line in edit.after.splitlines()]
    return f"{where}\n\n{code_block(excerpt('\n'.join([*removed, *added]), MAX_EDIT), 'diff')}"


def _logs(problem: Problem, after: StepRun | None) -> list[str]:
    name = f"{problem.job.id}: {prose(problem.step.label)}"
    if problem.reproduction is None:
        log = code_block(excerpt(problem.log, MAX_LOG))
        return [details(f"CI log of {name}", log)] if problem.log else []
    before = problem.reproduction.example
    parts = [_log(before, f"Before: {name} {problem.reproduction.behavior}")]
    if after:
        parts.append(_log(after, f"After: {name} {'passes' if after.result.passed else 'fails'}"))
    return parts


def _log(run: StepRun, summary: str) -> str:
    text = excerpt(clean_log(run.result.output), MAX_LOG)
    return details(summary, code_block(f"$ {run.result.command.strip()}\n{text}"))


def _test_counts(state: State) -> str:
    before = state.suite.before.tests if state.suite else None
    suite = state.verification.suite if state.verification else None
    if state.suite and state.outcome is Outcome.FIXED and suite is None:
        return "I didn't compare the full test suite, because it takes too long."
    after = suite.tests if suite else None
    if not before or not after:
        return ""
    failed_before, failed_after = (
        sum(counts.failed for counts in run.values()) for run in (before, after)
    )
    ran = sum(counts.ran for counts in after.values())
    return (
        f"Full test suite: {ran} ran and {failed_after} failed. "
        f"Before the fix, {failed_before} failed."
    )
