"""Works through the queue of runs, one at a time, because a sandbox may need several GB."""

import logging
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import timedelta
from pathlib import Path

from githubkit.exception import GitHubException
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import Graph
from redtogreen.flow.intake import find_problems
from redtogreen.flow.services import Services
from redtogreen.flow.state import CiResult, Issue, Origin, State
from redtogreen.github.app import App
from redtogreen.github.events import FailedRun, LabeledIssue, Start, fix_branch
from redtogreen.github.logs import until_failure
from redtogreen.github.project import Project
from redtogreen.github.publisher import GitHubPublisher
from redtogreen.github.store import Run, Status, Store
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Sandboxes
from redtogreen.settings import Caps

log = logging.getLogger(__name__)

IDLE_SECONDS = 2.0
LONGEST_WAIT = timedelta(hours=2)
CI_LOG_CHARACTERS = 20_000
BROKEN = (
    "I had to stop because of a problem on my side, so this failure still needs a person. "
    "The details are in my server's log."
)


class Worker:
    def __init__(
        self,
        app: App,
        store: Store,
        graph: Graph,
        sandboxes: Sandboxes,
        model: BaseChatModel,
        prices: Prices,
        caps: Caps,
        folder: Path,
        git_url: str = "https://github.com",
        small_model: bool = False,
    ) -> None:
        self._app = app
        self._store = store
        self._graph = graph
        self._sandboxes = sandboxes
        self._model = model
        self._prices = prices
        self._caps = caps
        self._folder = folder
        self._git_url = git_url
        self._small_model = small_model

    def run_until(self, stop: threading.Event) -> None:
        while not stop.is_set():
            if not self.work_once():
                stop.wait(IDLE_SECONDS)

    def work_once(self) -> bool:
        """Handle the next run in the queue. Return False if there is none."""
        run = self._store.claim()
        if run is None:
            return False
        try:
            self._continue(run)
        except Exception:
            # Stays in the server's log. Errors can hold private addresses, so none is published.
            log.exception("run %s was interrupted", run.id)
            if self._store.retry_or_fail(run.id) is Status.FAILED:
                self._apologize(run)
        return True

    def _apologize(self, run: Run) -> None:
        """Tell people that nothing more will come, in case GitHub itself isn't the problem."""
        with suppress(GitHubException):
            project = self._app.project(run.start.installation, run.start.repository)
            commit = _commit_to_work_on(run.start, project)
            if commit:
                project.comment(BROKEN, _origin(run.start).thread, commit)

    def _continue(self, run: Run) -> None:
        """Start the run, or go on from the last step that was saved."""
        config: RunnableConfig = {"configurable": {"thread_id": run.id}}
        saved = self._graph.get_state(config)
        state = State.model_validate(saved.values) if saved.values else None
        project = self._app.project(run.start.installation, run.start.repository)
        commit = state.commit if state else _commit_to_work_on(run.start, project)
        if commit is None:
            log.info("run %s is out of date", run.id)
            self._store.finish(run.id)
            return
        log.info("run %s %s", run.id, "goes on" if state else "starts")
        with self._services(run.start, project, commit, self._folder / run.id) as services:
            if state is None:
                first = _first_state(run.start, project, services, commit)
                self._graph.invoke(first, config, context=services)
            elif saved.interrupts:
                result = self._ci_result(run, project, state)
                if result is not None:
                    self._graph.invoke(Command(resume=result), config, context=services)
            else:
                self._graph.invoke(None, config, context=services)
        now = self._graph.get_state(config)
        state = State.model_validate(now.values)
        if now.interrupts and state.pull_request:
            log.info("run %s waits for CI on #%s", run.id, state.pull_request.number)
            self._store.wait(run.id, state.pull_request.commit)
        else:
            log.info("run %s ended: %s", run.id, state.outcome)
            self._store.finish(run.id)

    @contextmanager
    def _services(
        self, start: Start, project: Project, commit: str, folder: Path
    ) -> Iterator[Services]:
        """Download the commit with a short-lived token, and delete it afterwards."""
        repo = GitRepo.open(
            folder / f"{commit}.git",
            f"{self._git_url}/{start.repository}.git",
            commit,
            self._app.read_token(start.installation, start.repository),
        )
        try:
            yield Services(
                sandboxes=self._sandboxes,
                model=self._model,
                prices=self._prices,
                caps=self._caps,
                repos=folder,
                publisher=GitHubPublisher(project, repo),
                small_model=self._small_model,
            )
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def _ci_result(self, run: Run, project: Project, state: State) -> CiResult | None:
        """Return how CI went on the pull request, or None if it is still running."""
        if state.pull_request is None:
            return None
        status = project.ci_status(state.pull_request.commit)
        if status is None:
            too_late = run.waited is not None and run.waited > LONGEST_WAIT
            return CiResult(status="missing") if too_late else None
        passed, failed_runs = status
        text = "\n\n".join(
            f"{name}:\n{until_failure(log)[-CI_LOG_CHARACTERS:]}"
            for failed_run in failed_runs
            for name, log in project.failed_logs(failed_run).items()
        )
        return CiResult(status="passed" if passed else "failed", logs=text)


def _commit_to_work_on(start: Start, project: Project) -> str | None:
    """Return the newest commit of the branch, or None if it isn't the one that failed.

    Then somebody has moved on in the meantime, and may have fixed the problem already.
    """
    newest = project.newest_commit(start.branch)
    outdated = isinstance(start, FailedRun) and newest != start.commit
    return None if outdated else newest


def _origin(start: Start) -> Origin:
    return Origin(
        repository=start.repository,
        installation=start.installation,
        branch=start.branch,
        fix_branch=fix_branch(start),
        thread=start.pull_request if isinstance(start, FailedRun) else start.number,
    )


def _first_state(start: Start, project: Project, services: Services, commit: str) -> State:
    origin = _origin(start)
    if isinstance(start, LabeledIssue):
        issue = Issue(number=start.number, title=start.title, body=start.body)
        return State(commit=commit, issue=issue, origin=origin)
    state = State(commit=commit, origin=origin)
    repo = services.repo(state)
    workflow = parse_workflow(repo.read(start.workflow), repo.find)
    problems = find_problems(workflow, project.failed_logs(start.run))
    note = "" if problems else "I couldn't match the failure to a step that runs on Linux."
    return state.model_copy(update={"problems": problems, "note": note})
