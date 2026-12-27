import pytest

from redtogreen.benchmark.judge import start_on_push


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
