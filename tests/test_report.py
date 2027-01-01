"""Checks what people get to read, and that untrusted text can't do anything there."""

import pytest

from redtogreen.checks.models import Rejection, Rule, TestEdit, Verdict
from redtogreen.checks.results import TestCounts
from redtogreen.flow.budget import Spent
from redtogreen.flow.job import StepRun
from redtogreen.flow.markdown import INVISIBLE_SPACE, code_block, prose
from redtogreen.flow.report import write_report, write_title
from redtogreen.flow.reproduce import Reproduction
from redtogreen.flow.state import (
    Category,
    Diagnosis,
    Outcome,
    Problem,
    Proposal,
    Review,
    State,
    Suite,
    Verification,
)
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.sandbox import CommandResult


def _run(exit_code: int, output: str) -> StepRun:
    return StepRun(
        number=0,
        step="Run pytest",
        result=CommandResult(command="pytest", exit_code=exit_code, output=output, seconds=1),
        tests={"tests.test_shop::test_total": TestCounts(ran=1, failed=int(exit_code != 0))},
    )


def _state(outcome: Outcome, **changes: object) -> State:
    before, after = _run(1, "assert 13 == 30"), _run(0, "1 passed")
    edit = TestEdit(
        file="tests/test_shop.py", test="test_total", before="assert 13\n", after="assert 30\n"
    )
    step = RunnableStep(number=0, label="Run pytest", command="pytest")
    job = RunnableJob(id="test", name="test", python="3.12", runner="ubuntu-latest", steps=[step])
    problem = Problem(
        job=job,
        step=step,
        reproduction=Reproduction(setup=[], attempts=[before], later=[], failed_tests=set()),
        diagnosis=Diagnosis(category=Category.CODE_BUG, cause="It adds instead of multiplying."),
    )
    state = State(
        commit="",
        problems=[problem],
        suite=Suite(job=job, step=step, before=before),
        proposal=Proposal(
            patch="",
            explanation="Multiply.",
            workflow_suggestion="Use 3.13.",
            sandbox_problem="Mypy needs the internet.",
        ),
        verification=Verification(
            verdict=Verdict(test_edits=[edit]),
            checks=[after],
            suite=after,
            still_failing=["test: Run mypy"],
        ),
        outcome=outcome,
    )
    return state.model_copy(update=changes)


def test_fix_is_explained_with_logs_and_changed_expectations() -> None:
    report = write_report(_state(Outcome.FIXED))

    for expected in (
        "## Cause: code bug",
        "It adds instead of multiplying.",
        "Multiply.",
        "-assert 13\n+assert 30",
        "assert 13 == 30",
        "1 passed",
        "Full test suite: 1 ran and 0 failed. Before the fix, 1 failed.",
        "- `test: Run mypy`\n\nMypy needs the internet.",
    ):
        assert expected in report


def test_untested_fix_says_so_first_and_shows_the_log_from_ci() -> None:
    state = _state(Outcome.FIXED)
    diagnosis = Diagnosis(category=Category.LINT, cause="A typo.", same_failure=False)
    problem = state.problems[0].model_copy(update={"diagnosis": diagnosis, "log": "error: tpyo"})
    untested = state.model_copy(update={"problems": [problem]})

    report = write_report(untested)

    assert report.startswith("## Not tested")
    assert "error: tpyo" in report
    assert "assert 13 == 30" not in report
    assert "(untested)" in write_title(untested)
    assert "ntested" not in write_title(state) + write_report(state)


def test_pass_proves_nothing_if_the_command_was_incomplete() -> None:
    problem = _state(Outcome.FIXED).problems[0]
    passes = Reproduction(setup=[], attempts=[_run(0, "")], later=[], failed_tests=set())
    step = problem.step.model_copy(update={"script": "ruff ${{ steps.files.outputs.all }}"})

    whole = problem.model_copy(update={"reproduction": passes})
    incomplete = whole.model_copy(update={"step": step})

    assert (whole.can_be_fixed, whole.can_be_tested) == (False, False)
    assert (incomplete.can_be_fixed, incomplete.can_be_tested) == (True, False)


def test_approval_by_the_reviewer_does_not_sound_like_a_guarantee() -> None:
    approved = _state(Outcome.FIXED, review=Review(concerns=[], can_be_merged=True))
    doubted = _state(
        Outcome.FIXED, review=Review(concerns=["a.py: too\nslow"], can_be_merged=False)
    )

    assert "would merge it. In my largest test, it also approved" in write_report(approved)
    assert "has doubts:\n\n- a.py: too slow" in write_report(doubted)
    assert "AI review" not in write_report(_state(Outcome.GAVE_UP, review=approved.review))


def test_one_model_call_is_not_plural() -> None:
    report = write_report(_state(Outcome.FIXED, spent=Spent(model_calls=1)))

    assert "1 model call," in report
    assert "1 model calls" not in report


def test_rejected_fix_is_explained() -> None:
    verdict = Verdict(rejections=[Rejection(rule=Rule.TEST_DELETED, detail="tests/a.py: test_b")])

    report = write_report(_state(Outcome.GAVE_UP, verification=Verification(verdict=verdict)))

    assert "it deletes a test: tests/a.py: test_b" in report
    assert "## Fix" not in report


@pytest.mark.parametrize("outcome", [o for o in Outcome if o is not Outcome.FIXED])
def test_every_other_outcome_says_that_nothing_was_fixed(outcome: Outcome) -> None:
    assert write_report(_state(outcome)).startswith(("I didn't", "I stopped", "A fix would"))


@pytest.mark.parametrize(
    "attack",
    ["@octocat", "fixes #12", "GH-12", "https://evil.example", "[x](http://evil)", "www.evil.com"],
)
def test_mentions_and_links_are_disarmed(attack: str) -> None:
    assert INVISIBLE_SPACE in prose(attack)


def test_html_and_headings_are_shown_as_text() -> None:
    assert prose("<img src=x>\n# Approved") == "&lt;img src=x>\n\\# Approved"


def test_code_in_backticks_is_not_changed() -> None:
    assert prose("remove `@pytest.mark.skip` and `a < b`") == (
        "remove `@pytest.mark.skip` and `a < b`"
    )


def test_log_cannot_end_its_code_block() -> None:
    assert code_block("```\n@everyone\n```").startswith("````\n")
