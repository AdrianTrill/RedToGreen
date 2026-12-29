"""Tests that the baselines get a fair chance."""

from pathlib import Path
from unittest.mock import create_autospec

import pytest
from docker import DockerClient
from langchain_core.messages import AIMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from redtogreen.benchmark.attempt import prepare
from redtogreen.benchmark.formatters import (
    configured_tools,
    fixing_commands,
    run_formatters,
)
from redtogreen.benchmark.one_prompt import Repair, ask_about_issue, ask_once
from redtogreen.flow.budget import Prices
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Limits, Sandboxes
from redtogreen.settings import Caps
from tests.helpers import case_of
from tests.scripted import ScriptedModel, call

STYLE_FIXES = ["-import os", "+def is_free(parcel: Parcel, order_cents: int) -> bool:"]


def _services(folder: Path, model: ScriptedModel, sandboxes: Sandboxes | None = None) -> Services:
    return Services(
        sandboxes=sandboxes or create_autospec(Sandboxes, instance=True),
        model=model,
        prices=Prices(input=0, output=0),
        caps=Caps(),
        repos=folder,
    )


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
            ("pip install typos\ntypos .", ["typos . --write-changes"]),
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
            pytest.param("black --check .", STYLE_FIXES[1:], id="nothing installs the tool"),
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
        repo, problems = prepare(case_of(demo_repo, "lint", "lint", "ruff check ."), tmp_path)
        if script:
            (problem,) = problems
            step = problem.step.model_copy(update={"command": script})
            later = [other for other in problem.job.steps if other.number > step.number]
            job = problem.job.model_copy(update={"steps": [step, *later]})
            problems = [problem.model_copy(update={"job": job, "step": step})]

        services = _services(tmp_path, ScriptedModel(answers=[]), DockerSandboxes(docker_client))
        patch, spent = run_formatters(services, repo, problems, Limits())

        assert all(change in patch for change in expected)
        assert ".github/workflows" not in patch
        assert spent.model_calls == 0

    @pytest.mark.docker
    @pytest.mark.usefixtures("local")
    def test_formatters_run_even_if_the_failed_step_is_unknown(
        self, docker_client: DockerClient, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo, _ = prepare(case_of(demo_repo, "lint", "lint", "ruff check ."), tmp_path)
        services = _services(tmp_path, ScriptedModel(answers=[]), DockerSandboxes(docker_client))

        patch, _ = run_formatters(services, repo, [], Limits())

        assert all(change in patch for change in STYLE_FIXES)

    @pytest.mark.usefixtures("local")
    def test_one_prompt_sees_the_files_in_the_log(self, demo_repo: Path, tmp_path: Path) -> None:
        output = (
            "Read /home/runner/work/demo/demo/pyproject.toml\n"
            "parcels/pricing.py:20: AssertionError"  # The log names this one from inside src.
        )
        repo, problems = prepare(case_of(demo_repo, "code-bug", "test", "pytest", output), tmp_path)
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

        patch, _, spent = ask_once(_services(tmp_path, model), repo, problems, {})

        assert "def billable_kg" in model.asked[0][1].text
        assert "[build-system]" in model.asked[0][1].text
        assert "+    return ceil(max(" in patch
        assert "+A new file." in patch
        assert "ignored" not in patch
        assert spent.model_calls == 1

    @pytest.mark.usefixtures("local")
    def test_one_prompt_reads_whole_files_until_its_memory_is_full(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        """Long logs begin with tests that pass, so the files named last matter most."""
        output = "first.py PASSED\nlast.py:7: in test_total\nparcels/pricing.py:20: AssertionError"
        repo, problems = prepare(case_of(demo_repo, "code-bug", "test", "pytest", output), tmp_path)
        content = "price = 1\n" * 30_000
        added = {"first.py": content.encode(), "last.py": content.encode()}
        repo.start_from(repo.replace(repo.original_tree, added))
        edits = [{"path": "NOTE.md", "old": "", "new": "A new file.\n"}]
        model = ScriptedModel(answers=[call("Repair", explanation="", edits=edits)])

        ask_once(_services(tmp_path, model), repo, problems, {})

        question = model.asked[0][1].text
        assert question.count(content) == 1
        parts = [question.index(part) for part in ("last.py:", "parcels/pricing.py:", "<ci-log")]
        assert parts == sorted(parts)

    @pytest.mark.usefixtures("local")
    def test_one_prompt_sees_the_log_even_if_the_failed_step_is_unknown(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo, _ = prepare(case_of(demo_repo, "code-bug", "test", "pytest"), tmp_path)
        edits = [{"path": "NOTE.md", "old": "", "new": "A new file.\n"}]
        model = ScriptedModel(answers=[call("Repair", explanation="", edits=edits)])
        logs = {
            "test (3.12)": "parcels/pricing.py:20: AssertionError\n##[error]Process failed\nBye"
        }

        ask_once(_services(tmp_path, model), repo, [], logs)

        question = model.asked[0][1].text
        assert "The job 'test (3.12)' failed." in question
        assert "def billable_kg" in question

    def test_one_prompt_knows_the_rules_for_its_changes(self) -> None:
        assert "occurs exactly once" in str(convert_to_openai_tool(Repair))

    @pytest.mark.usefixtures("local")
    def test_issue_comes_with_the_files_that_match_it_best(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo, _ = prepare(case_of(demo_repo, "code-bug", "test", "pytest"), tmp_path)
        issue = Issue(number=1, title="Wrong price", body="The billable weight isn't rounded up.")
        edits = [{"path": "NOTE.md", "old": "", "new": "A new file.\n"}]
        model = ScriptedModel(answers=[call("Repair", explanation="Round up.", edits=edits)])

        patch, said, _ = ask_about_issue(_services(tmp_path, model), repo, issue)

        assert "def billable_kg" in model.asked[0][1].text
        assert "+A new file." in patch
        assert said == "Round up."

    @pytest.mark.usefixtures("local")
    def test_one_prompt_is_asked_once_more_if_its_answer_cannot_be_used(
        self, demo_repo: Path, tmp_path: Path
    ) -> None:
        repo, problems = prepare(case_of(demo_repo, "code-bug", "test", "pytest"), tmp_path)
        edits = [{"path": "src/parcels/pricing.py", "old": "not in the file", "new": "x"}]
        unusable = [AIMessage("I would have to think"), call("Repair", explanation="", edits=edits)]

        patch, said, spent = ask_once(
            _services(tmp_path, ScriptedModel(answers=unusable)), repo, problems, {}
        )

        assert not patch
        assert said.startswith("Its changes don't fit the files.")
        assert spent.model_calls == 2
