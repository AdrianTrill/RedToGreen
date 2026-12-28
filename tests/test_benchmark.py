"""Tests what the numbers depend on: hidden answers, fair baselines and correct counting."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import create_autospec, patch

import pytest
from docker import DockerClient
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from githubkit import GitHub
from githubkit.exception import GitHubException, RateLimitExceeded
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from redtogreen.benchmark.attempt import Attempt, System, Try, is_open, prepare, save
from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.ci_run import ForkPublisher
from redtogreen.benchmark.forks import CiPausedError, Forks, ProjectGoneError
from redtogreen.benchmark.formatters import (
    configured_tools,
    fixing_commands,
    run_formatters,
)
from redtogreen.benchmark.judge import Conclusion, Judge
from redtogreen.benchmark.one_prompt import ask_about_issue, ask_once
from redtogreen.benchmark.report import write_tables
from redtogreen.benchmark.select import (
    Checked,
    Verdict,
    check_failed_jobs,
    random_order,
    unsuitable,
    usable_so_far,
)
from redtogreen.checks.models import Rejection, Rule
from redtogreen.flow.budget import Prices
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, State
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Limits
from redtogreen.settings import Caps
from tests.fake_github import serve
from tests.scripted import ScriptedModel, call

STYLE_FIXES = ["-import os", "+def is_free(parcel: Parcel, order_cents: int) -> bool:"]
LOG = """\
##[group]Run {command}
##[endgroup]
{output}
##[error]Process completed with exit code 1.
"""


def _case(demo: Path, branch: str, job: str, command: str, output: str = "") -> Case:
    show = ["git", "-C", str(demo), "show", f"{branch}:.github/workflows/ci.yml"]
    parse = ["git", "-C", str(demo), "rev-parse", branch]
    return Case(
        id="1",
        owner="owner",
        name="demo",
        commit=subprocess.run(parse, check=True, capture_output=True, text=True).stdout.strip(),
        workflow_path=".github/workflows/ci.yml",
        workflow=subprocess.run(show, check=True, capture_output=True, text=True).stdout,
        logs={job: LOG.format(command=command, output=output)},
    )


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch, demo_repo: Path) -> None:
    monkeypatch.setattr(Case, "url", str(demo_repo))


class TestHiddenAnswers:
    def test_case_has_no_room_for_an_answer(self, demo_repo: Path) -> None:
        case = _case(demo_repo, "lint", "lint", "ruff check .")

        with pytest.raises(ValidationError):
            Case.model_validate({**case.model_dump(), "sha_success": "abc"})

    @pytest.mark.usefixtures("local")
    def test_project_comes_without_history(self, demo_repo: Path, tmp_path: Path) -> None:
        case = _case(demo_repo, "lint", "lint", "ruff check .")

        repo, (problem,) = prepare(case, tmp_path)

        folder = tmp_path / f"{case.commit}.git"
        count = ["git", f"--git-dir={folder}", "rev-list", "--count", "HEAD"]
        assert subprocess.run(count, capture_output=True, text=True).stdout == "1\n"
        assert repo.commit != case.commit
        assert problem.step.label == "Run ruff check ."


class TestJudge:
    @pytest.mark.usefixtures("local")
    def test_patch_fits_even_if_it_touches_the_workflow(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        """The dataset's workflow differs from the project's, and the systems only saw the first."""
        case = _case(demo_repo, "lint", "lint", "ruff check .")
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
        case = _case(demo_repo, "lint", "lint", "ruff check .")
        forks = create_autospec(Forks, instance=True)
        project = forks.project.return_value
        project.push.side_effect = ["first", "second"]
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

    def test_lost_connection_does_not_waste_a_run(
        self, demo_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("redtogreen.benchmark.ci_run.POLL_SECONDS", 0)
        judge = create_autospec(Judge, instance=True)
        judge.start.side_effect = [GitHubException("connection lost"), "abc"]
        publisher = ForkPublisher(judge, _case(demo_repo, "lint", "lint", "ruff check ."))

        publisher.publish(State(commit=""))

        assert [attempt.pushed for attempt in publisher.tries] == ["abc"]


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

    def test_unreadable_and_special_cases_are_ruled_out(self, demo_repo: Path) -> None:
        case = _case(demo_repo, "lint", "lint", "ruff check .")
        special = case.workflow.replace("ubuntu-latest", "self-hosted")

        assert unsuitable(case) is None
        assert unsuitable(case.model_copy(update={"workflow": special})) is Verdict.SPECIAL_MACHINE
        assert unsuitable(case.model_copy(update={"workflow": "a: ["})) is Verdict.UNCLEAR

    def test_only_failures_on_linux_are_usable(self, demo_repo: Path) -> None:
        case = _case(demo_repo, "lint", "lint", "ruff check .")
        workflow = case.workflow.replace("ubuntu-latest", "windows-latest", 1)
        windows_lint = case.model_copy(update={"workflow": workflow})

        assert check_failed_jobs(case, ["lint", "test"]) is Verdict.USABLE
        assert check_failed_jobs(windows_lint, ["lint", "test"]) is Verdict.NOT_LINUX
        assert check_failed_jobs(windows_lint, ["test"]) is Verdict.USABLE
        assert check_failed_jobs(case, ["unknown"]) is Verdict.UNCLEAR
        assert check_failed_jobs(case, []) is Verdict.UNCLEAR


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


class TestBaselines:
    @pytest.mark.parametrize(
        ("script", "expected"),
        [
            ("black --check --diff src", ["black src"]),
            ("isort --check-only . && echo ok", ["isort . && echo ok"]),
            ("ruff check .", ["ruff check . --fix"]),
            ("ruff check --fix .", ["ruff check --fix ."]),
            ("ruff format --check .", ["ruff format ."]),
            ("poetry run black \\\n  --check .", ["poetry run black    ."]),
            ("pip install black\npytest\nmypy .", []),
            ("pre-commit run --all-files", ["pre-commit run --all-files"]),
        ],
    )
    def test_checks_become_fixes(self, script: str, expected: list[str]) -> None:
        assert fixing_commands(script) == expected

    def test_configured_tools_are_used_if_ci_hides_them_in_a_script(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo = GitRepo.fetch(tmp_path / "repo.git", str(demo_repo), "lint")
        (command,) = configured_tools(repo)
        assert command.endswith("ruff check --fix .; ruff format .")

        repo.start_from(repo.replace(repo.original_tree, {".pre-commit-config.yaml": b"repos: []"}))
        assert configured_tools(repo)[-1] == "pre-commit run --all-files"

    @pytest.mark.docker
    @pytest.mark.usefixtures("local")
    @pytest.mark.parametrize(
        ("script", "expected"),
        [
            pytest.param("", STYLE_FIXES, id="an earlier step installs the tool"),
            pytest.param(
                "pip install ruff && echo '# tidy' >> .github/workflows/ci.yml\nruff check .",
                STYLE_FIXES,
                id="the same step installs it",
            ),
            pytest.param("echo tidy >> README.md", ["+tidy"], id="the step fixes files itself"),
        ],
    )
    def test_formatters_fix_style_without_a_model(
        self,
        docker_client: DockerClient,
        demo_repo: Path,
        tmp_path: Path,
        script: str,
        expected: list[str],
    ) -> None:
        repo, problems = prepare(_case(demo_repo, "lint", "lint", "ruff check ."), tmp_path)
        if script:
            (problem,) = problems
            step = problem.step.model_copy(update={"command": script})
            later = [other for other in problem.job.steps if other.number > step.number]
            job = problem.job.model_copy(update={"steps": [step, *later]})
            problems = [problem.model_copy(update={"job": job, "step": step})]

        patch, spent = run_formatters(_services(docker_client, tmp_path), repo, problems, Limits())

        assert all(change in patch for change in expected)
        assert ".github/workflows" not in patch
        assert spent.model_calls == 0

    @pytest.mark.docker
    @pytest.mark.usefixtures("local")
    def test_one_prompt_sees_the_files_in_the_log(
        self, docker_client: DockerClient, demo_repo: Path, tmp_path: Path
    ) -> None:
        output = (
            "Read /home/runner/work/demo/demo/pyproject.toml\n"
            "parcels/pricing.py:20: AssertionError"  # The log names this one from inside src.
        )
        repo, problems = prepare(_case(demo_repo, "code-bug", "test", "pytest", output), tmp_path)
        edits = [
            {
                "path": "src/parcels/pricing.py",
                "old": "return round(max(",
                "new": "return ceil(max(",
            },
            {"path": "src/parcels/pricing.py", "old": "not in the file", "new": "ignored"},
            {"path": "NOTE.md", "old": "", "new": "A new file.\n"},
        ]
        model = ScriptedModel(answers=[call("Repair", explanation="Round up.", edits=edits)])

        patch, _, spent = ask_once(_services(docker_client, tmp_path, model), repo, problems)

        assert "def billable_kg" in model.asked[0][1].text
        assert "[build-system]" in model.asked[0][1].text
        assert "+    return ceil(max(" in patch
        assert "+A new file." in patch
        assert "ignored" not in patch
        assert spent.model_calls == 1

    @pytest.mark.docker
    @pytest.mark.usefixtures("local")
    def test_issue_comes_with_the_files_that_match_it_best(
        self, docker_client: DockerClient, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo, _ = prepare(_case(demo_repo, "code-bug", "test", "pytest"), tmp_path)
        issue = Issue(number=1, title="Wrong price", body="The billable weight isn't rounded up.")
        no_answer = AIMessage("I would have to think about this for")
        model = ScriptedModel(
            answers=[no_answer, call("Repair", explanation="Round up.", edits=[])]
        )

        _, said, spent = ask_about_issue(_services(docker_client, tmp_path, model), repo, issue)

        assert "def billable_kg" in model.asked[0][1].text
        assert said == "Round up.", "without a usable answer, it is asked once more"
        assert spent.model_calls == 2


def _services(client: DockerClient, folder: Path, model: ScriptedModel | None = None) -> Services:
    return Services(
        sandboxes=DockerSandboxes(client),
        model=model or ScriptedModel(answers=[]),
        prices=Prices(input=0, output=0),
        caps=Caps(),
        repos=folder,
    )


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
        results = {
            System.REDTOGREEN: {
                case: self._attempt(System.REDTOGREEN, case, passed) for case in "123"
            },
            System.ONE_PROMPT: {
                "1": self._attempt(System.ONE_PROMPT, "1", passed),
                "2": self._attempt(System.ONE_PROMPT, "2"),
                "3": self._attempt(System.ONE_PROMPT, "3"),
            },
        }

        tables = write_tables(results, {"All cases": ["1", "2", "3"]})

        assert "| RedToGreen | 3 (100%) | 44% to 100% |" in tables
        assert "| One prompt | 1 (33%) | 6% to 79% |" in tables
        assert "RedToGreen fixed 2 cases that it didn't, and missed 0" in tables
        assert "from PyPI\n\nNone." in tables

        results[System.ONE_PROMPT]["1"].downloaded_itself = True
        tables = write_tables(results, {"All cases": ["1", "2", "3"]})
        assert "- One prompt: 1\n\n### All cases without such a run (2)" in tables
        assert "| One prompt | 0 (0%) |" in tables

        del results[System.ONE_PROMPT]["3"]
        with pytest.raises(ValueError, match="no result yet: one-prompt 3"):
            write_tables(results, {"All cases": ["1", "2", "3"]})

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
