"""Checks what is different without a key, when a small model runs on the user's own computer."""

import json
from io import BytesIO
from pathlib import Path
from urllib.error import URLError

import pytest
from pydantic import ValidationError

from redtogreen.flow import model
from redtogreen.flow.job import StepRun
from redtogreen.flow.model import connect, missing_small_model
from redtogreen.flow.reproduce import Reproduction
from redtogreen.flow.small import diagnose
from redtogreen.flow.state import Category, Problem
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.sandbox import CommandResult
from redtogreen.settings import SMALL_MODEL, Settings

LARGE = {
    "LLM_BASE_URL": "https://models.example/v1",
    "LLM_API_KEY": "key",
    "LLM_MODEL": "large",
    "LLM_INPUT_PRICE": "0.1",
    "LLM_OUTPUT_PRICE": "0.2",
}


@pytest.fixture
def no_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> pytest.MonkeyPatch:
    """Start without any setting, whatever this computer's own .env says."""
    monkeypatch.chdir(tmp_path)
    for name in LARGE:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _run(exit_code: int, output: str) -> StepRun:
    result = CommandResult(command="x", exit_code=exit_code, output=output, seconds=1)
    return StepRun(number=0, step="x", result=result)


def _problem(command: str, log: str = "", *attempts: StepRun) -> Problem:
    step = RunnableStep(number=0, label="Check", command=command)
    job = RunnableJob(id="ci", name="ci", python="3.12", runner="ubuntu-latest", steps=[step])
    seen = Reproduction(setup=[], attempts=[*attempts], later=[], failed_tests=set())
    return Problem(job=job, step=step, log=log, reproduction=seen if attempts else None)


def test_small_model_is_used_without_any_setting(no_settings: pytest.MonkeyPatch) -> None:
    settings = Settings()

    assert settings.uses_small_model
    assert connect(settings).openai_api_base == "http://127.0.0.1:11434/v1"


def test_empty_lines_in_the_env_file_count_as_no_setting(no_settings: pytest.MonkeyPatch) -> None:
    Path(".env").write_text("".join(f"{name}=\n" for name in LARGE))

    assert Settings().uses_small_model


def test_key_for_a_larger_model_is_enough_to_switch(no_settings: pytest.MonkeyPatch) -> None:
    for name, value in LARGE.items():
        no_settings.setenv(name, value)

    assert not Settings().uses_small_model


def test_forgotten_price_is_an_error(no_settings: pytest.MonkeyPatch) -> None:
    """The cap on the cost of a run would do nothing without it."""
    for name, value in LARGE.items():
        if name != "LLM_OUTPUT_PRICE":
            no_settings.setenv(name, value)

    with pytest.raises(ValidationError, match="LLM_OUTPUT_PRICE"):
        Settings()


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        ([f"{SMALL_MODEL}:latest"], ""),
        (["other:4b"], "ollama create redtogreen-small"),
        (None, "needs Ollama"),
    ],
)
def test_missing_model_is_explained(
    monkeypatch: pytest.MonkeyPatch, installed: list[str] | None, expected: str
) -> None:
    def answer(url: str, timeout: float) -> BytesIO:
        if installed is None:
            raise URLError("refused")
        return BytesIO(json.dumps({"models": [{"name": name} for name in installed]}).encode())

    monkeypatch.setattr(model, "urlopen", answer)

    assert expected in missing_small_model()
    assert bool(missing_small_model()) is bool(expected)


@pytest.mark.parametrize(
    ("command", "log", "expected"),
    [
        ("ruff check .", "a.py:1:1: F401 unused", Category.LINT),
        ("make lint", "error: 2 files", Category.LINT),
        ("pip install -e .", "No matching distribution", Category.DEPENDENCY),
        ("pip install -e .", "error: Connection timed out", Category.INFRASTRUCTURE),
        ("pytest", "E   assert 1 == 2", Category.CODE_BUG),
    ],
)
def test_kind_of_failure_is_found_without_a_model(
    command: str, log: str, expected: Category
) -> None:
    assert diagnose(_problem(command, log)).category is expected


def test_test_that_sometimes_passes_is_flaky() -> None:
    assert diagnose(_problem("pytest", "", _run(1, ""), _run(0, ""))).category is Category.FLAKY


def test_other_error_in_the_sandbox_is_noticed() -> None:
    log = "a.py:3: error: Name is not defined"

    same = diagnose(_problem("mypy .", log, _run(1, "a.py:9: error: Name is not defined")))
    other = diagnose(_problem("mypy .", log, _run(1, "error: no such command")))

    assert (same.same_failure, other.same_failure) == (True, False)
