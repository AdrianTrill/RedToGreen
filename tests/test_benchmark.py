"""Tests what the numbers depend on: hidden answers, a fair selection and correct counting."""

import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from redtogreen.benchmark.attempt import Attempt, System, Try, is_open, prepare, save
from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.forks import CiPausedError
from redtogreen.benchmark.judge import Conclusion
from redtogreen.benchmark.report import write_tables
from redtogreen.benchmark.select import (
    Checked,
    Verdict,
    check_failed_jobs,
    divide,
    random_order,
    unsuitable,
    usable_so_far,
)
from redtogreen.checks.models import Rejection, Rule
from redtogreen.flow.state import Review
from tests.helpers import case_of


class TestHiddenAnswers:
    def test_case_has_no_room_for_an_answer(self, demo_repo: Path) -> None:
        case = case_of(demo_repo, "lint", "lint", "ruff check .")

        with pytest.raises(ValidationError):
            Case.model_validate({**case.model_dump(), "sha_success": "abc"})

    @pytest.mark.usefixtures("local")
    def test_project_comes_without_history(self, demo_repo: Path, tmp_path: Path) -> None:
        case = case_of(demo_repo, "lint", "lint", "ruff check .")

        repo, (problem,) = prepare(case, tmp_path)

        folder = tmp_path / f"{case.commit}.git"
        count = ["git", f"--git-dir={folder}", "rev-list", "--count", "HEAD"]
        assert subprocess.run(count, capture_output=True, text=True).stdout == "1\n"
        assert repo.commit != case.commit
        assert problem.step.label == "Run ruff check ."


class TestSelection:
    def test_order_is_random_but_always_the_same(self) -> None:
        ids = [str(number) for number in range(100)]

        assert random_order(ids) == random_order(ids[::-1])
        assert random_order(ids) != ids
        assert sorted(random_order(ids)) == sorted(ids)

    def test_fast_projects_get_no_advantage(self) -> None:
        """Case 3 is done, but case 2 comes first and is still open."""
        checked = {
            "1": Checked(id="1", verdict=Verdict.USABLE),
            "3": Checked(id="3", verdict=Verdict.USABLE),
        }

        assert usable_so_far(["1", "2", "3"], checked) == ["1"]

    def test_no_case_is_in_two_sets(self) -> None:
        usable = [str(number) for number in range(300)]

        sets = divide(usable)

        assert [len(cases) for cases in sets.values()] == [15, 50, 44, 150]
        assert [case for cases in sets.values() for case in cases] == usable[:259]

    def test_unreadable_and_special_cases_are_ruled_out(self, demo_repo: Path) -> None:
        case = case_of(demo_repo, "lint", "lint", "ruff check .")
        special = case.workflow.replace("ubuntu-latest", "self-hosted")

        assert unsuitable(case) is None
        assert unsuitable(case.model_copy(update={"workflow": special})) is Verdict.SPECIAL_MACHINE
        assert unsuitable(case.model_copy(update={"workflow": "a: ["})) is Verdict.UNCLEAR

    def test_only_failures_on_linux_are_usable(self, demo_repo: Path) -> None:
        case = case_of(demo_repo, "lint", "lint", "ruff check .")
        workflow = case.workflow.replace("ubuntu-latest", "windows-latest", 1)
        windows_lint = case.model_copy(update={"workflow": workflow})

        assert check_failed_jobs(case, ["lint", "test"]) is Verdict.USABLE
        assert check_failed_jobs(windows_lint, ["lint", "test"]) is Verdict.NOT_LINUX
        assert check_failed_jobs(windows_lint, ["test"]) is Verdict.USABLE
        assert check_failed_jobs(case, ["unknown"]) is Verdict.UNCLEAR
        assert check_failed_jobs(case, []) is Verdict.UNCLEAR


def _crash() -> Attempt:
    raise RuntimeError("a bug, or an outage")


class TestCounting:
    def _attempt(self, system: System, case: str, *results: Try) -> Attempt:
        return Attempt(case=case, system=system, outcome="", tries=list(results))

    def test_only_the_real_check_counts(self) -> None:
        passed = Try(patch="x", passes_sandbox=True, conclusion=Conclusion.PASSED)
        failed = Try(patch="x", passes_sandbox=True, conclusion=Conclusion.FAILED)
        cheated = passed.model_copy(
            update={"broken_rules": [Rejection(rule=Rule.TEST_DELETED, detail="")]}
        )

        wrong_then_right = self._attempt(System.REDTOGREEN, "1", failed, passed)
        assert (wrong_then_right.fixed_at_once, wrong_then_right.fixed) == (False, True)
        assert wrong_then_right.wrong_fix
        assert not self._attempt(System.ONE_PROMPT, "1", cheated).fixed
        assert not self._attempt(System.ONE_PROMPT, "1").wrong_fix

    def test_tables_compare_the_same_cases(self) -> None:
        passed = Try(patch="x", passes_sandbox=True, conclusion=Conclusion.PASSED)
        failed = Try(patch="x", passes_sandbox=False)
        results = {
            System.REDTOGREEN: {
                case: self._attempt(System.REDTOGREEN, case, passed) for case in "123"
            },
            System.ONE_PROMPT: {
                "1": self._attempt(System.ONE_PROMPT, "1", passed),
                "2": self._attempt(System.ONE_PROMPT, "2", failed),
                "3": self._attempt(System.ONE_PROMPT, "3"),
            },
        }

        tables = write_tables(results, {"All cases": ["1", "2", "3"]})

        assert "| RedToGreen | 3 (100%) | 44% to 100% |" in tables
        assert "| One prompt | 1 (33%) | 6% to 79% |" in tables
        assert "| 1 of 2 (50%) |" in tables
        assert "| One prompt: fixed | 2 | 0 | 50.0% |" in tables
        assert "| One prompt: wrong patch | 0 | 1 | 100.0% |" in tables
        assert "from PyPI\n\nNone." in tables

        results[System.ONE_PROMPT]["1"].downloaded_itself = True
        tables = write_tables(results, {"All cases": ["1", "2", "3"]})
        assert "- One prompt: 1\n\n### All cases without such a run (2)" in tables
        assert "| One prompt | 0 (0%) |" in tables

        del results[System.ONE_PROMPT]["3"]
        with pytest.raises(ValueError, match="no result yet: one-prompt 3"):
            write_tables(results, {"All cases": ["1", "2", "3"]})

    def test_tables_tell_how_tests_and_reviews_relate_to_the_real_check(self) -> None:
        good, bad = (
            Review(concerns=[], can_be_merged=True),
            Review(concerns=["x"], can_be_merged=False),
        )
        tries = [
            Try(patch="x", passes_sandbox=True, conclusion=Conclusion.PASSED, review=good),
            Try(patch="x", passes_sandbox=False, conclusion=Conclusion.PASSED, review=good),
            Try(patch="x", passes_sandbox=False, review=bad),
            Try(patch="x", passes_sandbox=True),
        ]
        attempts = {
            str(n): self._attempt(System.REDTOGREEN, str(n), t) for n, t in enumerate(tries)
        }

        tables = write_tables({System.REDTOGREEN: attempts}, {"All cases": list(attempts)})

        assert "| Tested in the sandbox | 1 of 2 (50%) |" in tables
        assert "| Untested | 1 of 2 (50%) |" in tables
        assert "| The reviewer would merge it | 2 of 2 (100%) |" in tables
        assert "| The reviewer has doubts | 0 of 1 (0%) |" in tables
        assert "| The reviewer has no opinion | 0 of 1 (0%) |" in tables

    def test_crash_counts_as_not_fixed_after_three_tries(self, tmp_path: Path) -> None:
        file = tmp_path / "1.json"

        for _ in range(3):
            assert is_open(file)
            save(file, "1", System.REDTOGREEN, _crash)

        assert not is_open(file)
        saved = Attempt.model_validate_json(file.read_text())
        assert (saved.outcome, saved.fixed) == ("crashed: RuntimeError", False)

    def test_case_stays_open_while_ci_is_paused(self, tmp_path: Path) -> None:
        def paused() -> Attempt:
            raise CiPausedError

        for _ in range(5):
            save(tmp_path / "1.json", "1", System.REDTOGREEN, paused)

        assert is_open(tmp_path / "1.json")

    def test_case_that_crashed_can_still_be_fixed(self, tmp_path: Path) -> None:
        file = tmp_path / "1.json"
        save(file, "1", System.REDTOGREEN, _crash)
        passed = Try(patch="x", passes_sandbox=True, conclusion=Conclusion.PASSED)

        save(file, "1", System.REDTOGREEN, lambda: self._attempt(System.REDTOGREEN, "1", passed))

        assert Attempt.model_validate_json(file.read_text()).fixed
        assert not is_open(file)
