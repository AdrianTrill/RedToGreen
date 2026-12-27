"""Runs benchmark 2: issues from SWE-rebench, each in a container that Harbor prepares."""

import json
import logging
import shutil
import subprocess
from enum import StrEnum
from functools import partial
from pathlib import Path

from pydantic import BaseModel

from redtogreen.benchmark.attempt import Attempt, Solution, System, Try, is_open, save
from redtogreen.benchmark.judge import Conclusion

log = logging.getLogger(__name__)

DATASET = "ibragim-badertdinov/swe-rebench-07-2026"
HARBOR = "harbor==0.31.0"
AGENTS = {
    System.REDTOGREEN: "redtogreen.benchmark.harbor_agents:RedToGreenAgent",
    System.ONE_PROMPT: "redtogreen.benchmark.harbor_agents:OnePromptAgent",
}
DOES_NOTHING = "nop"
APPLIES_OWN_FIX = "oracle"


class Verdict(StrEnum):
    USABLE = "usable"
    PASSES_ALREADY = "its hidden tests pass without a fix"
    FIX_FAILS = "its own fix fails here"


class CheckedTask(BaseModel):
    id: str
    verdict: Verdict


class HarborError(Exception):
    """Harbor couldn't finish a run, so it says nothing about the system."""


class _AgentResult(BaseModel):
    metadata: dict[str, object] | None = None


class _VerifierResult(BaseModel):
    rewards: dict[str, float] = {}


class _Problem(BaseModel):
    exception_type: str
    exception_message: str


class _Trial(BaseModel):
    """The part of Harbor's result file that matters here."""

    agent_result: _AgentResult | None = None
    verifier_result: _VerifierResult | None = None
    exception_info: _Problem | None = None

    @property
    def passed(self) -> bool:
        """Tell whether the hidden tests passed. Tests that never end count as failed."""
        problem = self.exception_info
        if problem and problem.exception_type != "VerifierTimeoutError":
            raise HarborError(f"{problem.exception_type}: {problem.exception_message}")
        rewards = self.verifier_result.rewards if self.verifier_result else {}
        return rewards.get("reward") == 1


class IssueBenchmark:
    def __init__(self, work: Path, results: Path) -> None:
        self._tasks = work / DATASET.split("/")[1]
        self._jobs = work / "harbor-jobs"
        self._results = results
        self._checked_file = results / "tasks.jsonl"

    @property
    def usable(self) -> list[str]:
        return [task.id for task in self._checked() if task.verdict is Verdict.USABLE]

    def python_tasks(self) -> list[str]:
        """List the tasks about Python projects. Nothing else is read from their hidden files."""
        if not self._tasks.exists():
            _harbor("download", DATASET, "--export", "--output-dir", str(self._tasks.parent))
        configs = sorted(self._tasks.glob("*/tests/config.json"))
        return [
            file.parent.parent.name
            for file in configs
            if json.loads(file.read_text())["language"] == "python"
        ]

    def select(self, tasks: list[str]) -> None:
        """Keep the tasks that can be judged here: they fail, and their own fix makes them pass."""
        known = {task.id for task in self._checked()}
        for task in tasks:
            if task in known:
                continue
            if self._run(task, DOES_NOTHING).passed:
                verdict = Verdict.PASSES_ALREADY
            else:
                fixed = self._run(task, APPLIES_OWN_FIX).passed
                verdict = Verdict.USABLE if fixed else Verdict.FIX_FAILS
            with self._checked_file.open("a") as file:
                file.write(CheckedTask(id=task, verdict=verdict).model_dump_json() + "\n")
            log.info("%s: %s", task, verdict)

    def run(self, system: System, tasks: list[str]) -> None:
        """Let a system work on all tasks that have no result yet, or that crashed."""
        folder = self._results / system
        folder.mkdir(parents=True, exist_ok=True)

        def run_one(task: str) -> Attempt:
            return _to_attempt(task, system, self._run(task, AGENTS[system]))

        for task in tasks:
            file = folder / f"{task}.json"
            if is_open(file):
                save(file, task, system, partial(run_one, task))

    def _checked(self) -> list[CheckedTask]:
        if not self._checked_file.exists():
            return []
        lines = self._checked_file.read_text().splitlines()
        return [CheckedTask.model_validate_json(line) for line in lines]

    def _run(self, task: str, agent: str) -> _Trial:
        """Run one task in Harbor and read what came out."""
        job = f"{task}-{agent.rpartition(':')[2]}"
        shutil.rmtree(self._jobs / job, ignore_errors=True)
        _harbor(
            *("run", "--path", str(self._tasks / task), "--agent", agent),
            # The tasks give an agent 50 minutes. Here, the systems' own limit of 60 has to count.
            *("--agent-timeout-multiplier", "2"),
            *("--jobs-dir", str(self._jobs), "--job-name", job, "--yes"),
        )
        results = list((self._jobs / job).glob("*/result.json"))
        if len(results) != 1:
            raise HarborError(f"There is no result for {job}")
        return _Trial.model_validate_json(results[0].read_text())


def _to_attempt(task: str, system: System, trial: _Trial) -> Attempt:
    conclusion = Conclusion.PASSED if trial.passed else Conclusion.FAILED
    metadata = trial.agent_result.metadata if trial.agent_result else None
    solution = Solution.model_validate(metadata)
    proposed = Try(
        patch=solution.patch,
        passes_sandbox=not solution.broken_rules,
        broken_rules=solution.broken_rules,
        conclusion=conclusion,
    )
    return Attempt(
        case=task,
        system=system,
        outcome=solution.outcome,
        tries=[proposed] if solution.patch else [],
        spent=solution.spent,
        downloaded_itself=solution.downloaded_itself,
    )


def _harbor(*arguments: str) -> None:
    done = subprocess.run(
        ["uv", "run", "--with", HARBOR, "harbor", *arguments], capture_output=True, text=True
    )
    if done.returncode != 0:
        raise HarborError(done.stdout[-2_000:] + done.stderr[-2_000:])
