import pytest

from redtogreen.github.workflow import parse_workflow

WORKFLOW = """
on: push
jobs:
  test:
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: {version}
      - run: |
          pip install .
          pytest
      - name: Check types
        run: mypy
"""


def test_steps_are_named_as_on_github() -> None:
    job = parse_workflow(WORKFLOW.format(version='"3.11"')).jobs["test"]

    assert [step.label for step in job.steps] == [
        "Run actions/checkout@v7",
        "Run actions/setup-python@v7",
        "Run pip install .",
        "Check types",
    ]


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ('"3.10"', "3.10"),
        ("3.9", "3.9"),
        ('"3.13.1"', "3.13"),
        ('"3.x"', "3.12"),
        ("pypy3.9", "3.12"),
    ],
)
def test_python_version_comes_from_setup_python(written: str, expected: str) -> None:
    assert parse_workflow(WORKFLOW.format(version=written)).jobs["test"].python == expected
