import pytest

from redtogreen.github.matrix import combinations
from redtogreen.github.workflow import RunnableStep, parse_workflow, suite_steps

WORKFLOW = """
on: push
env:
  LEVEL: workflow
  DEBUG: true
jobs:
  lint:
    name: Lint on ${{ matrix.python }}
    strategy:
      matrix:
        python: ["3.10", "3.13"]
    runs-on: ubuntu-latest
    steps:
      - run: pip install ruff pytest
      - run: ruff check .
  test:
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
        python-version: ["3.11", "3.12"]
    env:
      LEVEL: job
    defaults:
      run:
        working-directory: backend
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: ${{ matrix.python-version }}
      - run: |
          echo ${{ matrix.python-version }}
          pytest
        env:
          LEVEL: ${{ env.LEVEL }}/step
      - if: runner.os == 'Windows'
        run: choco install make
      - name: Check types
        run: mypy
        working-directory: tools
"""


def test_job_is_found_by_the_name_that_github_shows() -> None:
    workflow = parse_workflow(WORKFLOW)

    for shown, matrix in {
        "Lint on 3.13": {"python": "3.13"},
        "test (ubuntu-latest, 3.12)": {"os": "ubuntu-latest", "python-version": "3.12"},
        "test (3.12, ubuntu-latest, extra)": {"os": "ubuntu-latest", "python-version": "3.12"},
    }.items():
        found = workflow.find(shown)
        assert found is not None
        assert found[0] == matrix
    assert workflow.find("deploy") is None


def test_values_are_filled_in() -> None:
    job = parse_workflow(WORKFLOW).runnable(
        "test", {"os": "ubuntu-latest", "python-version": "3.11"}
    )

    assert (job.python, job.on_linux) == ("3.11", True)
    assert [(step.number, step.label) for step in job.steps] == [
        (0, "Run actions/checkout@v7"),
        (1, "Run actions/setup-python@v7"),
        (2, "Run echo 3.11"),
        (4, "Check types"),
    ]
    step = job.step(2)
    assert step.command == "echo 3.11\npytest\n"
    assert step.env == {"LEVEL": "job/step", "DEBUG": "true"}
    assert (step.folder, job.step(4).folder) == ("backend", "tools")


def test_running_the_tests_is_not_part_of_the_preparation() -> None:
    workflow = parse_workflow("""
jobs:
  test:
    steps:
      - uses: actions/checkout@v7
      - run: pip install tox pytest
      - run: tox -e py
      - run: tox -e style
""")

    job = workflow.runnable("test", {})

    assert [step.command for step in job.preparation(before=3)] == ["pip install tox pytest"]


def test_test_suite_is_found_but_not_its_installation() -> None:
    workflow = parse_workflow(WORKFLOW)
    failed = workflow.runnable("lint", {"python": "3.10"}).model_copy(update={"python": "3.12"})

    found = [(job.id, job.python, step.number) for job, step in suite_steps([workflow], [failed])]

    assert found == [("test", "3.12", 2), ("test", "3.11", 2)], "the same Python version first"


def test_failed_job_runs_the_test_suite_with_its_own_values() -> None:
    workflow = parse_workflow("""
jobs:
  test:
    strategy:
      matrix:
        python: [py38, py39]
    steps:
      - name: Test on ${{ matrix.python }}
        run: tox -e ${{ matrix.python }}
""")
    failed = workflow.runnable("test", {"python": "py39"})

    job, step = next(suite_steps([workflow], [failed]))

    assert (job, step.label, step.command) == (failed, "Test on py39", "tox -e py39")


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
    text = WORKFLOW.replace("${{ matrix.python-version }}\n      - run", f"{written}\n      - run")

    assert parse_workflow(text).runnable("test", {}).python == expected


def test_matrix_follows_include_and_exclude() -> None:
    matrix = {
        "os": ["linux", "mac"],
        "python": [3.11, 3.12],
        "exclude": [{"os": "mac", "python": 3.11}],
        "include": [{"os": "linux", "coverage": True}, {"os": "windows", "python": 3.12}],
    }

    assert combinations(matrix) == [
        {"os": "linux", "python": 3.11, "coverage": True},
        {"os": "linux", "python": 3.12, "coverage": True},
        {"os": "mac", "python": 3.12},
        {"os": "windows", "python": 3.12},
    ]


def test_matrix_that_is_computed_in_ci_is_left_empty() -> None:
    assert combinations("${{ fromJSON(needs.setup.outputs.matrix) }}") == [{}]


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("pip install -e . && pytest", True),
        ("python -m unittest discover", True),
        ("make unit-tests", True),
        ("pip install \\\n  ruff \\\n  pytest", False),
        ("uv sync --group pytest; ruff check .", False),
        ("tox --parallel auto", True),
        ("python -m tox -e py39-django42 -- -x", True),
        ("tox run -e lint", False),
        ("nox -rs tests-3.12", True),
        ("nox --session=typing", False),
    ],
)
def test_installations_and_other_checks_are_not_test_suites(script: str, expected: bool) -> None:
    assert RunnableStep(number=0, label="", command=script).runs_tests is expected


ACTIONS = {
    ".github/actions/install/action.yml": """
inputs:
  python: {required: true}
  extra: {default: dev}
runs:
  using: composite
  steps:
    - uses: actions/setup-python@v7
      with: {python-version: "${{ inputs.python }}"}
    - run: pip install .[${{ inputs.extra }}]
    - if: inputs.extra == 'docs'
      run: pip install sphinx
    - uses: ./.github/actions/report
      with: {text: "Python ${{ inputs.python }}"}
""",
    ".github/actions/report/action.yaml": """
inputs: {text: {required: true}}
runs: {using: composite, steps: [{run: "echo '${{ inputs.text }}'"}]}
""",
    ".github/actions/script/action.yml": "runs: {using: node24, main: index.js}",
}


def test_the_project_s_own_actions_are_unfolded() -> None:
    workflow = parse_workflow(
        """
jobs:
  test:
    strategy: {matrix: {python: ["3.11"]}}
    steps:
      - uses: ./.github/actions/install
        with: {python: "${{ matrix.python }}"}
      - if: runner.os == 'Windows'
        uses: ./.github/actions/install
      - uses: ./.github/actions/script
      - uses: ./.github/actions/missing
      - run: pytest
""",
        ACTIONS.get,
    )

    job = workflow.runnable("test", {"python": "3.11"})

    assert job.python == "3.11"
    assert [step.command or step.action for step in job.steps] == [
        "actions/setup-python@v7",
        "pip install .[dev]",
        "echo 'Python 3.11'",
        "./.github/actions/script",
        "./.github/actions/missing",
        "pytest",
    ]
