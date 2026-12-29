"""Picks the cases of benchmark 1.

Old CI setups stop working. So a case only counts if it still fails today, and if its original fix
still passes. Cases are checked in a random order that a fixed seed decides, until there are enough.
"""

import json
import logging
import random
import re
import time
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from itertools import islice
from pathlib import Path

import yaml
from githubkit.exception import GitHubException
from pydantic import BaseModel, ValidationError

from redtogreen.benchmark.ci_cases import Answer, Case, save_logs
from redtogreen.benchmark.forks import ProjectGoneError
from redtogreen.benchmark.judge import Conclusion, Judge
from redtogreen.github.workflow import FOLDER, parse_workflow
from redtogreen.gitrepo import GitError

log = logging.getLogger(__name__)

SEED = 2026
SIZES = {"development": 15, "test": 50, "second-test": 44, "third-test": 150}
"""They are filled one after the other. Each further test was added after the one before."""
AT_ONCE = 12
STARTS_AT_ONCE = 4
POLL_SECONDS = 20
LONGEST_RUN = timedelta(hours=2)
GITHUB_RUNNER = re.compile(
    r"(ubuntu-(latest|2[246]\.04)(-arm)?|windows-(latest|20\d\d)|macos-(latest|\d\d)(-\w+)?)?"
)


COMMIT_GONE = re.compile(r"not our ref|couldn't find remote ref|repository .* not found", re.I)


class Verdict(StrEnum):
    USABLE = "usable"
    SPECIAL_MACHINE = "a job needs a machine that GitHub doesn't offer for free"
    NOT_LINUX = "a job fails on Windows or macOS"
    UNCLEAR = "the workflow or its failed jobs can't be read"
    GONE = "the project or commit is gone"
    PASSES_NOW = "it no longer fails"
    PAUSED = "GitHub has paused CI on its fork"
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
        jobs = [job for _, job in parse_workflow(case.workflow).all_runnable]
    except (yaml.YAMLError, ValidationError, ValueError, KeyError, TypeError):
        return Verdict.UNCLEAR
    if not case.workflow_path.startswith(FOLDER):
        return Verdict.UNCLEAR
    if any(not GITHUB_RUNNER.fullmatch(job.runner) for job in jobs):
        return Verdict.SPECIAL_MACHINE
    return None


def check_failed_jobs(case: Case, failed: Iterable[str]) -> Verdict:
    """Look at the jobs that failed today. RedToGreen only supports Linux."""
    workflow = parse_workflow(case.workflow)
    found = [workflow.find(name) for name in failed]
    if not found or None in found:
        return Verdict.UNCLEAR
    on_linux = all(match and match[1].on_linux for match in found)
    return Verdict.USABLE if on_linux else Verdict.NOT_LINUX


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
        self._logs = work / "logs"
        self.checked = {item.id: item for item in read_checked(self._checked_file)}
        self._pending = self._read_pending()
        self._starting: dict[str, Future[_Pending]] = {}

    def run(self, chosen_file: Path) -> None:
        """Work until enough cases are usable, and write down the choice as it grows.

        The order is fixed, so a case that is chosen once stays chosen.
        """
        self._look_at_pending()
        with ThreadPoolExecutor(max_workers=STARTS_AT_ONCE) as pool:
            while len(usable := self._usable()) < sum(SIZES.values()):
                _write_choice(chosen_file, usable)
                self._start_more(pool)
                time.sleep(POLL_SECONDS)
                self._collect_started()
                self._look_at_pending()
                log.info(
                    "%d usable, %d checked, %d starting, %d running",
                    len(usable),
                    len(self.checked),
                    len(self._starting),
                    len(self._pending),
                )
            pool.shutdown(cancel_futures=True)
        _write_choice(chosen_file, usable)

    def _usable(self) -> list[str]:
        return usable_so_far(self._order, self.checked)

    def _start_more(self, pool: ThreadPoolExecutor) -> None:
        for case_id in self._order:
            if len(self._pending) + len(self._starting) >= AT_ONCE:
                return
            if case_id in self.checked or case_id in self._pending or case_id in self._starting:
                continue
            verdict = unsuitable(self._cases[case_id])
            if verdict:
                self._note(Checked(id=case_id, verdict=verdict))
            else:
                self._starting[case_id] = pool.submit(self._start, self._cases[case_id])

    def _start(self, case: Case) -> _Pending:
        fixed_commit = self._answers[case.id].fixed_commit
        return _Pending(
            id=case.id,
            unfixed_commit=self._judge.start(case, "unfixed", case.commit),
            fixed_commit=self._judge.start(case, "original-fix", fixed_commit),
            started=datetime.now(UTC),
        )

    def _collect_started(self) -> None:
        """Take over what has started. After a network error, the case gets another turn."""
        for case_id, start in list(self._starting.items()):
            if not start.done():
                continue
            del self._starting[case_id]
            try:
                self._pending[case_id] = start.result()
            except ProjectGoneError:
                self._note(Checked(id=case_id, verdict=Verdict.GONE))
            except ValueError:
                self._note(Checked(id=case_id, verdict=Verdict.UNCLEAR))
            except (GitError, GitHubException) as error:
                if COMMIT_GONE.search(str(error)):
                    self._note(Checked(id=case_id, verdict=Verdict.GONE))
                else:
                    log.warning("case %s: %s, trying again later", case_id, repr(error)[:200])
        self._save_pending()

    def _look_at_pending(self) -> None:
        for pending in list(self._pending.values()):
            case = self._cases[pending.id]
            try:
                unfixed = self._judge.conclusion(case, pending.unfixed_commit)
                fixed = self._judge.conclusion(case, pending.fixed_commit)
                verdict = _judge_both(unfixed, fixed)
                if verdict is Verdict.USABLE:
                    logs = self._judge.failed_logs(case, pending.unfixed_commit)
                    save_logs(self._logs, case.id, logs)
                    verdict = check_failed_jobs(case, logs)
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


def divide(usable: list[str]) -> dict[str, list[str]]:
    """Fill one set after the other. So a case stays in its set when more sets are added."""
    rest = iter(usable)
    return {name: list(islice(rest, size)) for name, size in SIZES.items()}


def _write_choice(file: Path, usable: list[str]) -> None:
    file.write_text(json.dumps({"seed": SEED, **divide(usable)}, indent=2) + "\n")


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
