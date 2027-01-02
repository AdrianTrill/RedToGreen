"""Tests the real check: a project's own CI, running on a fork."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import create_autospec, patch

import pytest
from docker import DockerClient
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from githubkit import GitHub
from githubkit.exception import GitHubException, RateLimitExceeded

from redtogreen.benchmark.attempt import Attempt, System, prepare
from redtogreen.benchmark.ci_run import CiBenchmark, ForkPublisher
from redtogreen.benchmark.forks import CiPausedError, Forks, ProjectGoneError
from redtogreen.benchmark.judge import Conclusion, Judge, start_on_push
from redtogreen.flow.budget import Prices
from redtogreen.flow.services import Services
from redtogreen.flow.state import State
from redtogreen.sandbox import DockerSandboxes, Sandboxes
from redtogreen.settings import Caps
from tests.fake_github import serve
from tests.helpers import case_of
from tests.scripted import ScriptedModel, call


class TestJudge:
    @pytest.mark.usefixtures("local")
    def test_patch_fits_even_if_it_touches_the_workflow(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        """The dataset's workflow differs from the project's, and the systems only saw the first."""
        case = case_of(demo_repo, "lint", "lint", "ruff check .")
        case = case.model_copy(update={"workflow": case.workflow.replace("ruff check .", "ruff .")})
        repo, _ = prepare(case, tmp_path)
        edited = case.workflow.replace("ruff .", "true").encode()
        patch = repo.diff(repo.replace(repo.original_tree, {case.workflow_path: edited, "a": b""}))
        forks = create_autospec(Forks, instance=True)

        Judge(forks, tmp_path / "judge").start(case, "test", case.commit, patch)

        pushed, tree = forks.project.return_value.push.call_args.args[:2]
        assert "a" in pushed.list_folder(".", tree)
        assert "on: push\n" in pushed.read(case.workflow_path, tree)
        assert "- run: ruff .\n" in pushed.read(case.workflow_path, tree), "not the edited one"

    @pytest.mark.usefixtures("local")
    def test_same_files_are_only_checked_once(self, demo_repo: Path, tmp_path: Path) -> None:
        case = case_of(demo_repo, "lint", "lint", "ruff check .")
        forks = create_autospec(Forks, instance=True)
        project = forks.project.return_value
        project.push.side_effect = ["first", "second", "third"]
        judge = Judge(forks, tmp_path)
        assert judge.start(case, "redtogreen-1", case.commit) == "first"
        project.ci_status.return_value = None
        assert judge.conclusion(case, "first") is Conclusion.RUNNING
        project.ci_status.return_value = (True, [])
        assert judge.conclusion(case, "first") is Conclusion.PASSED

        later = Judge(forks, tmp_path)

        assert later.start(case, "one-prompt", case.commit) == "first"
        other = "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+new\n"
        assert later.start(case, "one-prompt", case.commit, other) == "second"

        project.ci_has_started.return_value = False
        assert later.start(case, "one-prompt", case.commit) == "third", "this fork is a new one"

    def test_lost_connection_does_not_waste_a_run(
        self, demo_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("redtogreen.benchmark.ci_run.POLL_SECONDS", 0)
        judge = create_autospec(Judge, instance=True)
        judge.start.side_effect = [GitHubException("connection lost"), "abc"]
        case = case_of(demo_repo, "lint", "lint", "ruff check .")
        publisher = ForkPublisher(judge, case, System.REDTOGREEN)

        publisher.publish(State(commit=""))

        assert [attempt.pushed for attempt in publisher.tries] == ["abc"]

    @pytest.mark.usefixtures("local")
    def test_trouble_in_the_sandbox_does_not_count_against_a_baseline(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        sandboxes = create_autospec(Sandboxes, instance=True)
        sandboxes.open.side_effect = RuntimeError("a bug in RedToGreen")
        edit = {"path": "fix.txt", "old": "", "new": "fixed"}
        services = Services(
            sandboxes=sandboxes,
            model=ScriptedModel(answers=[call("Repair", explanation="Done.", edits=[edit])]),
            prices=Prices(input=0, output=0),
            caps=Caps(),
            repos=tmp_path,
        )
        judge = create_autospec(Judge, instance=True)
        judge.start.return_value = "abc"
        judge.conclusion.return_value = Conclusion.PASSED

        benchmark = CiBenchmark(services, judge, tmp_path / "results", tmp_path / "records")
        benchmark.run(System.ONE_PROMPT, [case_of(demo_repo, "lint", "lint", "ruff check .")], 1)

        saved = (tmp_path / "results" / "one-prompt" / "1.json").read_text()
        assert Attempt.model_validate_json(saved).fixed

    @pytest.mark.docker
    @pytest.mark.usefixtures("local")
    def test_small_model_has_results_of_its_own(
        self, docker_client: DockerClient, demo_repo: Path, tmp_path: Path
    ) -> None:
        services = Services(
            sandboxes=DockerSandboxes(docker_client),
            model=ScriptedModel(answers=[]),
            prices=Prices(input=0, output=0),
            caps=Caps(),
            repos=tmp_path,
            small_model=True,
        )
        judge = create_autospec(Judge, instance=True)
        judge.start.return_value = "abc"
        judge.conclusion.return_value = Conclusion.PASSED

        benchmark = CiBenchmark(services, judge, tmp_path / "results", tmp_path / "records")
        benchmark.run(System.SMALL_MODEL, [case_of(demo_repo, "lint", "lint", "ruff check .")], 1)

        saved = (tmp_path / "results" / "redtogreen-small" / "1.json").read_text()
        attempt = Attempt.model_validate_json(saved)
        assert (attempt.system, attempt.fixed) == (System.SMALL_MODEL, True)


class TestForks:
    """Trouble on GitHub's side must not count against a project."""

    def _requests(
        self,
        *answers: JSONResponse,
        ask: Callable[[Forks], object] = lambda forks: forks.project("owner", "project"),
    ) -> list[str]:
        """Ask for a fork while GitHub gives these answers, and return what was requested."""
        app = FastAPI()
        requests: list[str] = []
        left = iter(answers)

        @app.api_route("/{path:path}", methods=["GET", "PUT", "POST"])
        def answer(request: Request) -> JSONResponse:
            requests.append(f"{request.method} {request.url.path}")
            return next(left)

        with serve(app) as address:
            github = GitHub("token", base_url=address, auto_retry=False)
            with patch("redtogreen.benchmark.forks.WEBSITE", address):
                ask(Forks(github, "forks"))
        return requests

    def test_deleted_project_is_gone(self) -> None:
        with pytest.raises(ProjectGoneError):
            self._requests(JSONResponse({}, 404))

    def test_rate_limit_does_not_look_like_a_deleted_project(self) -> None:
        headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1"}
        with pytest.raises(RateLimitExceeded):
            self._requests(JSONResponse({}, 403, headers))

    def test_ci_is_switched_on_even_if_creating_the_fork_was_interrupted(self) -> None:
        original = {"name": "project", "full_name": "owner/project"}
        fork = {"name": "project", "source": original}
        requests = self._requests(JSONResponse(original), JSONResponse(fork), JSONResponse(None))
        assert requests[-1] == "PUT /repos/forks/project/actions/permissions"

    def test_fork_is_found_again_after_the_project_was_renamed(self) -> None:
        renamed = {"name": "new-name", "full_name": "owner/new-name"}
        fork = {"name": "project", "source": renamed}
        missing = JSONResponse({}, 404)
        requests = self._requests(
            JSONResponse(renamed), missing, JSONResponse(fork), JSONResponse(None)
        )
        assert requests[1:] == [
            "GET /repos/forks/new-name",
            "GET /repos/forks/project",
            "PUT /repos/forks/project/actions/permissions",
        ]

    def test_paused_ci_is_noticed(self) -> None:
        original = {"name": "project", "full_name": "owner/project"}
        fork = {"name": "project", "source": original}
        page = {"banner": "Workflows are not currently being run on this fork due to ..."}
        known = [JSONResponse(original), JSONResponse(fork), JSONResponse(None)]

        def ask(forks: Forks) -> None:
            forks.require_ci("owner", "project")

        assert self._requests(*known, JSONResponse({}), ask=ask)[-1] == "GET /forks/project/actions"
        with pytest.raises(CiPausedError):
            self._requests(*known, JSONResponse(page), ask=ask)


@pytest.mark.parametrize(
    "triggers",
    [
        "on: push",
        "on: [push, pull_request]",
        "'on':\n  pull_request:\n    branches: [main]\n\n  # nightly\n  schedule: []",
        "on:\n- push\n- pull_request",
        '"on" :\n  workflow_dispatch:',
    ],
)
def test_only_the_triggers_change(triggers: str) -> None:
    before = "name: CI  # keep this comment\n"
    after = "\nenv:\n  VERSION: 3.10\njobs:\n  test:\n    steps:\n      - run: echo on\n"

    assert start_on_push(f"{before}{triggers}{after}") == f"{before}on: push{after}".replace(
        "\n\n", "\n"
    )


def test_workflow_without_triggers_is_refused() -> None:
    with pytest.raises(ValueError, match="no triggers"):
        start_on_push("jobs: {}\n")
