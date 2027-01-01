"""Lets a system work on the cases of benchmark 1 and has every patch checked by the real CI."""

import contextlib
import logging
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path

from githubkit.exception import GitHubException
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command

from redtogreen.benchmark.attempt import Attempt, System, Try, is_open, prepare, save
from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.forks import CiPausedError
from redtogreen.benchmark.judge import Conclusion, Judge
from redtogreen.benchmark.one_prompt import ask_once
from redtogreen.benchmark.own_package import package_names, refusal, was_installed
from redtogreen.checks.patch import check_patch
from redtogreen.flow import nodes
from redtogreen.flow.budget import Meter, Spent
from redtogreen.flow.formatters import run_formatters
from redtogreen.flow.graph import build_app_graph
from redtogreen.flow.services import Services
from redtogreen.flow.state import SAVED_TYPES, CiResult, Problem, PullRequest, State
from redtogreen.flow.verify import verify
from redtogreen.github.logs import until_failure
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits
from redtogreen.sandbox.container import downloaded_packages

log = logging.getLogger(__name__)

POLL_SECONDS = 30
GITHUB_ATTEMPTS = 10
LONGEST_START = timedelta(minutes=15)
LONGEST_CI = timedelta(hours=2)
CI_LOG_CHARACTERS = 20_000


class ForkPublisher:
    """Stands in for the pull request: every fix goes to a fork, where the real CI runs."""

    def __init__(self, judge: Judge, case: Case, system: System) -> None:
        self._judge = judge
        self._case = case
        self._system = system
        self.tries: list[Try] = []

    def publish(self, state: State) -> PullRequest:
        patch = state.verification.verdict.patch if state.verification else ""
        label = f"{self._system}-{len(self.tries) + 1}"
        pushed = _patiently(lambda: self._judge.start(self._case, label, self._case.commit, patch))
        tested = not state.untested
        self.tries.append(
            Try(patch=patch, passes_sandbox=tested, pushed=pushed, review=state.review)
        )
        return PullRequest(number=1, commit=pushed)

    def comment(self, state: State) -> None:
        """There is nobody to talk to."""


class CiBenchmark:
    def __init__(self, services: Services, judge: Judge, results: Path, records: Path) -> None:
        self._services = services
        self._judge = judge
        self._results = results
        self._records = records
        """Everything that happened in a run, to learn from. Too large to publish."""

    def run(self, system: System, cases: list[Case], at_once: int) -> None:
        """Work on all cases that have no result yet, or that crashed."""
        folder = self._results / system
        folder.mkdir(parents=True, exist_ok=True)
        systems: dict[System, Callable[[Case, Path], Attempt]] = {
            System.REDTOGREEN: partial(self._redtogreen, System.REDTOGREEN),
            System.SMALL_MODEL: partial(self._redtogreen, System.SMALL_MODEL),
            System.ONE_PROMPT: self._one_prompt,
            System.FORMATTERS: self._formatters,
        }
        run_one = systems[system]

        def run_in_new_folder(case: Case) -> Attempt:
            self._judge.require_ci(case)
            with tempfile.TemporaryDirectory() as work:
                return run_one(case, Path(work))

        with ThreadPoolExecutor(max_workers=at_once) as pool:
            for case in cases:
                file = folder / f"{case.id}.json"
                if is_open(file):
                    pool.submit(save, file, case.id, system, partial(run_in_new_folder, case))

    def _redtogreen(self, system: System, case: Case, folder: Path) -> Attempt:
        """Run the same graph as the App, with a fork in place of the pull request."""
        packages: set[str] = set()
        downloaded_packages.set(packages)
        repo, problems = prepare(case, folder)
        publisher = ForkPublisher(self._judge, case, system)
        names = package_names(repo, case.name)
        services = replace(self._services, repos=folder, publisher=publisher, refuse=refusal(names))
        serializer = JsonPlusSerializer(allowed_msgpack_modules=SAVED_TYPES)
        graph = build_app_graph(InMemorySaver(serde=serializer))
        config: RunnableConfig = {"configurable": {"thread_id": case.id}}
        graph.invoke(State(commit=case.commit, problems=problems), config, context=services)
        while graph.get_state(config).interrupts:
            result = self._wait(case, publisher.tries[-1])
            graph.invoke(Command(resume=result), config, context=services)
        state = State.model_validate(graph.get_state(config).values)
        records = self._records / system
        records.mkdir(parents=True, exist_ok=True)
        (records / f"{case.id}.json").write_text(state.model_dump_json())
        return Attempt(
            case=case.id,
            system=system,
            outcome=f"{state.outcome}: {state.note}".rstrip(": "),
            tries=publisher.tries,
            spent=state.spent,
            downloaded_itself=was_installed(names, packages),
        )

    def _one_prompt(self, case: Case, folder: Path) -> Attempt:
        repo, problems = prepare(case, folder)
        patch, explanation, spent = ask_once(self._services, repo, problems, case.logs)
        return self._finish(
            System.ONE_PROMPT, case, folder, repo, problems, patch, explanation, spent
        )

    def _formatters(self, case: Case, folder: Path) -> Attempt:
        repo, problems = prepare(case, folder)
        patch, spent = run_formatters(self._services, repo, problems, Limits())
        outcome = "changed files" if patch else "changed nothing"
        return self._finish(System.FORMATTERS, case, folder, repo, problems, patch, outcome, spent)

    def _finish(
        self,
        system: System,
        case: Case,
        folder: Path,
        repo: GitRepo,
        problems: list[Problem],
        patch: str,
        outcome: str,
        spent: Spent,
    ) -> Attempt:
        """Check a baseline's patch in the sandbox, only to measure it, and then on GitHub."""
        attempt = Attempt(case=case.id, system=system, outcome=outcome, spent=spent)
        if not patch:
            return attempt
        packages: set[str] = set()
        downloaded_packages.set(packages)
        verdict = check_patch(repo, patch)
        result = Try(patch=verdict.patch, passes_sandbox=False, broken_rules=verdict.rejections)
        attempt.tries.append(result)
        if result.broken_rules:
            return attempt
        try:
            result.passes_sandbox = self._passes_sandbox(case, folder, repo, problems, patch)
        except Exception:
            # It is only a measurement, so trouble in the sandbox must not count against a baseline.
            log.exception("The patch of %s for case %s can't be tried here", system, case.id)
        attempt.downloaded_itself = was_installed(package_names(repo, case.name), packages)
        with contextlib.suppress(ValueError):
            result.pushed = _patiently(lambda: self._judge.start(case, system, case.commit, patch))
            self._wait(case, result)
        return attempt

    def _passes_sandbox(
        self, case: Case, folder: Path, repo: GitRepo, problems: list[Problem], patch: str
    ) -> bool:
        services = replace(self._services, repos=folder)
        meter = Meter(services.caps, services.prices, Spent())
        state = State(commit=case.commit, problems=problems)
        state = state.model_copy(update=nodes.reproduce(state, services, meter))
        checkable = [problem for problem in state.problems if problem.reproduction]
        if not checkable:
            return False
        result = verify(
            services.sandboxes,
            repo,
            checkable,
            lambda: nodes.measure_suite(state, services, meter),
            patch,
            Limits,
            services.cache,
        )
        return not result.verdict.rejections

    def _wait(self, case: Case, attempt: Try) -> CiResult:
        """Wait for the real CI and note its conclusion."""
        conclusion = self._ask_until(case, attempt.pushed, LONGEST_START)
        if conclusion is Conclusion.RUNNING:
            if not _patiently(lambda: self._judge.has_started(case, attempt.pushed)):
                raise CiPausedError("GitHub didn't start any workflow for the patch")
            conclusion = self._ask_until(case, attempt.pushed, LONGEST_CI)
        if conclusion is Conclusion.RUNNING:
            _patiently(lambda: self._judge.give_up(case, attempt.pushed))
        passed = conclusion is Conclusion.PASSED
        attempt.conclusion = Conclusion.PASSED if passed else Conclusion.FAILED
        logs = {} if passed else _patiently(lambda: self._judge.failed_logs(case, attempt.pushed))
        text = "\n\n".join(
            f"{name}:\n{until_failure(log)[-CI_LOG_CHARACTERS:]}" for name, log in logs.items()
        )
        return CiResult(status="passed" if passed else "failed", logs=text)

    def _ask_until(self, case: Case, pushed: str, limit: timedelta) -> Conclusion:
        deadline = time.monotonic() + limit.total_seconds()
        while True:
            conclusion = _patiently(lambda: self._judge.conclusion(case, pushed))
            if conclusion is not Conclusion.RUNNING or time.monotonic() >= deadline:
                return conclusion
            time.sleep(POLL_SECONDS)


def _patiently[T](ask: Callable[[], T]) -> T:
    """Ask GitHub again if that fails. Otherwise a lost connection would waste the whole run."""
    for _ in range(GITHUB_ATTEMPTS - 1):
        with contextlib.suppress(GitHubException):
            return ask()
        time.sleep(POLL_SECONDS)
    return ask()
