"""Picks the cases of benchmark 1.

Old CI setups stop working. So a case only counts if it still fails today, and if its original fix
still passes. Cases are checked in a random order that a fixed seed decides, until there are enough.
"""

import json
import logging
import random
import re
import time
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

import yaml
from githubkit.exception import GitHubException
from pydantic import BaseModel, ValidationError

from redtogreen.benchmark.ci_cases import Answer, Case
from redtogreen.benchmark.forks import ProjectGoneError
from redtogreen.benchmark.judge import Conclusion, Judge
from redtogreen.github.workflow import FOLDER, parse_workflow
from redtogreen.gitrepo import GitError

log = logging.getLogger(__name__)

SEED = 2026
DEVELOPMENT = 15
FINAL_TEST = 50
AT_ONCE = 6
POLL_SECONDS = 60
LONGEST_RUN = timedelta(hours=2)
GITHUB_RUNNER = re.compile(
    r"(ubuntu-(latest|2[246]\.04)(-arm)?|windows-(latest|20\d\d)|macos-(latest|\d\d)(-\w+)?)?"
)


class Verdict(StrEnum):
    USABLE = "usable"
    NOT_LINUX = "a job fails on Windows or macOS, or needs a special machine"
    UNCLEAR = "the workflow or its failed jobs can't be read"
    GONE = "the project or commit is gone"
    PASSES_NOW = "it no longer fails"
    FIX_FAILS = "its original fix fails today"
    TOO_SLOW = "its CI takes too long"


class Checked(BaseModel):
    id: str
    verdict: Verdict
    unfixed_commit: str = ""
    fixed_commit: str = ""


class _Pending(BaseModel):
    id: str
    unfixed_commit: str
    fixed_commit: str
    started: datetime


def random_order(ids: list[str]) -> list[str]:
    order = sorted(ids, key=int)
    random.Random(SEED).shuffle(order)
    return order


def usable_so_far(order: list[str], checked: dict[str, Checked]) -> list[str]:
    """Return the usable cases before the first open one, so that fast projects get no advantage."""
    usable: list[str] = []
    for case_id in order:
        if case_id not in checked:
            break
        if checked[case_id].verdict is Verdict.USABLE:
            usable.append(case_id)
    return usable


def unsuitable(case: Case) -> Verdict | None:
    """Rule out what can be ruled out without running anything."""
    try:
        workflow = parse_workflow(case.workflow)
        jobs = [job for _, job in workflow.all_runnable]
    except (yaml.YAMLError, ValidationError, ValueError, KeyError, TypeError):
        return Verdict.UNCLEAR
    failed = [workflow.find(name) for name in case.logs]
    if not case.workflow_path.startswith(FOLDER) or not failed or None in failed:
        return Verdict.UNCLEAR
    if any(found and not found[1].on_linux for found in failed):
        return Verdict.NOT_LINUX
    if any(not GITHUB_RUNNER.fullmatch(job.runner) for job in jobs):
        return Verdict.NOT_LINUX
    return None


class Selection:
    """Checks candidates and notes every result in a file, so that it can continue any time."""

    def __init__(
        self,
        cases: dict[str, Case],
        answers: dict[str, Answer],
        judge: Judge,
        results: Path,
        work: Path,
    ) -> None:
        self._cases = cases
        self._answers = answers
        self._judge = judge
        self._order = random_order(list(cases))
        self._checked_file = results / "candidates.jsonl"
        self._pending_file = work / "pending.json"
        self.checked = {item.id: item for item in read_checked(self._checked_file)}
        self._pending = self._read_pending()

    def run(self, wanted: int = DEVELOPMENT + FINAL_TEST) -> list[str]:
        """Work until enough cases are usable, and return them in their random order."""
        while len(usable := usable_so_far(self._order, self.checked)) < wanted:
            self._start_more()
            self._look_at_pending()
            log.info(
                "%d usable, %d checked, %d running",
                len(usable),
                len(self.checked),
                len(self._pending),
            )
            time.sleep(POLL_SECONDS)
        return usable[:wanted]

    def _start_more(self) -> None:
        for case_id in self._order:
            if len(self._pending) >= AT_ONCE:
                return
            if case_id in self.checked or case_id in self._pending:
                continue
            case = self._cases[case_id]
            verdict = unsuitable(case)
            if verdict:
                self._note(Checked(id=case_id, verdict=verdict))
                continue
            try:
                self._pending[case_id] = _Pending(
                    id=case_id,
                    unfixed_commit=self._judge.start(case, "unfixed", case.commit),
                    fixed_commit=self._judge.start(
                        case, "original-fix", self._answers[case_id].fixed_commit
                    ),
                    started=datetime.now(UTC),
                )
                self._save_pending()
            except (ProjectGoneError, GitError) as error:
                log.info("case %s: %s", case_id, str(error)[:200])
                self._note(Checked(id=case_id, verdict=Verdict.GONE))
            except ValueError:
                self._note(Checked(id=case_id, verdict=Verdict.UNCLEAR))
            except GitHubException as error:
                log.warning(
                    "case %s: GitHub said %s, trying again later", case_id, repr(error)[:200]
                )
                return

    def _look_at_pending(self) -> None:
        for pending in list(self._pending.values()):
            case = self._cases[pending.id]
            try:
                unfixed, _ = self._judge.conclusion(case, pending.unfixed_commit)
                fixed, _ = self._judge.conclusion(case, pending.fixed_commit)
                verdict = _judge_both(unfixed, fixed)
                if verdict is None and datetime.now(UTC) - pending.started > LONGEST_RUN:
                    verdict = Verdict.TOO_SLOW
                if verdict:
                    self._judge.give_up(case, pending.unfixed_commit)
                    self._judge.give_up(case, pending.fixed_commit)
            except GitHubException as error:
                log.warning("case %s: %s, trying again later", pending.id, repr(error)[:200])
                continue
            if verdict:
                del self._pending[pending.id]
                self._note(
                    Checked(
                        id=pending.id,
                        verdict=verdict,
                        unfixed_commit=pending.unfixed_commit,
                        fixed_commit=pending.fixed_commit,
                    )
                )
        self._save_pending()

    def _note(self, checked: Checked) -> None:
        self.checked[checked.id] = checked
        with self._checked_file.open("a") as file:
            file.write(checked.model_dump_json() + "\n")
        log.info("case %s: %s", checked.id, checked.verdict)

    def _read_pending(self) -> dict[str, _Pending]:
        if not self._pending_file.exists():
            return {}
        items = json.loads(self._pending_file.read_text())
        return {item["id"]: _Pending.model_validate(item) for item in items}

    def _save_pending(self) -> None:
        items = [item.model_dump(mode="json") for item in self._pending.values()]
        self._pending_file.write_text(json.dumps(items))


def read_checked(file: Path) -> list[Checked]:
    if not file.exists():
        return []
    return [Checked.model_validate_json(line) for line in file.read_text().splitlines()]


def _judge_both(unfixed: Conclusion, fixed: Conclusion) -> Verdict | None:
    """Decide as soon as one of the two runs rules the case out."""
    if unfixed is Conclusion.PASSED:
        return Verdict.PASSES_NOW
    if fixed is Conclusion.FAILED:
        return Verdict.FIX_FAILS
    if unfixed is Conclusion.FAILED and fixed is Conclusion.PASSED:
        return Verdict.USABLE
    return None
