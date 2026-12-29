"""Reads GitHub Actions workflow files, to find out which commands a job runs."""

import re
from collections.abc import Iterator, Sequence
from functools import cached_property
from typing import Any

import yaml
from pydantic import BaseModel, Field

from redtogreen.github.actions import as_command
from redtogreen.github.expressions import Context, fill_in, fill_in_script, is_true
from redtogreen.github.local_actions import ReadFile, unfold
from redtogreen.github.matrix import Combination, combinations
from redtogreen.github.step import Step

FOLDER = ".github/workflows/"
DEFAULT_PYTHON = "3.12"
SETS_UP_PYTHON = re.compile(r"(actions/setup-python|astral-sh/setup-uv)@")
RUNS_TESTS = re.compile(r"\b(pytest|py\.test|unittest)\b|\bmake\s+\S*test")
ENVIRONMENTS = re.compile(r"\b(tox|nox)\b(.*?\s(-\w*[es]|--sessions?)[\s=]*(?P<names>\S+))?")
TEST_ENVIRONMENT = re.compile(r"\bpy(py)?\d*\b|\b3\.\d+|test|unit|cov|\$")
SEPARATORS = re.compile(r"\n|&&|\|\||;")
INSTALLS = re.compile(r"\binstall\b|\buv\s+(add|sync)\b")

ON_THE_RUNNER: Context = {
    "runner": {"os": "Linux", "arch": "X64", "temp": "/tmp"},
    "github": {"workspace": "/workspace", "event_name": "push", "actor": "redtogreen"},
}


class Job(BaseModel):
    name: str | None = None
    runs_on: Any = Field(default="ubuntu-latest", alias="runs-on")
    uses: str | None = None
    strategy: dict[str, Any] = Field(default_factory=dict)
    env: dict[str, Any] = Field(default_factory=dict)
    defaults: dict[str, dict[str, str]] = Field(default_factory=dict)
    steps: list[Step] = Field(default_factory=list)


class RunnableStep(BaseModel):
    """A step with all values filled in."""

    number: int
    """Its position in the workflow file, which stays the same if other steps are skipped."""
    label: str
    """The name GitHub shows."""
    command: str | None
    """None if it can't run in the sandbox, as for most actions."""
    script: str = ""
    """The command as the workflow file has it, before any value is filled in."""
    action: str | None = None
    env: dict[str, str] = {}
    folder: str = ""

    @property
    def first_line(self) -> str:
        return (self.command or "").strip().split("\n")[0]

    @property
    def is_complete(self) -> bool:
        """Whether the command has all of its values. The output of an earlier step is missing."""
        return re.search(r"\$\{\{[^}]*\bsteps\.", self.script) is None

    @property
    def runs_tests(self) -> bool:
        script = (self.command or "").replace("\\\n", " ")
        return any(_runs_tests(command) for command in SEPARATORS.split(script))


class RunnableJob(BaseModel):
    """A job for one combination of its matrix, without the steps whose condition is false."""

    id: str
    name: str
    python: str
    runner: str
    """The machine it asks for, such as "ubuntu-latest"."""
    steps: list[RunnableStep]
    skipped: list[RunnableStep] = []
    """Steps whose condition isn't true here. It can depend on something that only CI knows."""

    @property
    def on_linux(self) -> bool:
        return not re.search(r"windows|macos", self.runner)

    def step(self, number: int) -> RunnableStep:
        return next(step for step in self.steps if step.number == number)

    def preparation(self, before: int) -> list[RunnableStep]:
        """The commands that set everything up for a step. Running the tests isn't part of that."""
        return [
            step
            for step in self.steps
            if step.number < before and step.command is not None and not step.runs_tests
        ]


class Workflow(BaseModel):
    env: dict[str, Any] = Field(default_factory=dict)
    defaults: dict[str, dict[str, str]] = Field(default_factory=dict)
    jobs: dict[str, Job]

    def runnable(self, job_id: str, matrix: Combination) -> RunnableJob:
        job = self.jobs[job_id]
        context: dict[str, Any] = {**ON_THE_RUNNER, "matrix": matrix, "env": {}}
        for level in (self.env, job.env):
            context["env"] = {**context["env"], **_filled(level, context)}
        folder = job.defaults.get("run", {}).get("working-directory") or self.defaults.get(
            "run", {}
        ).get("working-directory", "")
        steps: list[RunnableStep] = []
        skipped: list[RunnableStep] = []
        for number, step in enumerate(job.steps):
            inner = _inside(step, context)
            runnable = _runnable_step(number, step, inner or context, folder)
            if inner is not None:
                steps.append(runnable)
            else:
                skipped.append(runnable.model_copy(update={"command": None}))
        return RunnableJob(
            id=job_id,
            name=_shown_name(job_id, job, matrix, context),
            python=_python(job, context),
            runner=_runner(job.runs_on, context),
            steps=steps,
            skipped=skipped,
        )

    @cached_property
    def all_runnable(self) -> list[tuple[Combination, RunnableJob]]:
        """Every job in every combination of its matrix."""
        return [
            (matrix, self.runnable(job_id, matrix))
            for job_id, job in self.jobs.items()
            for matrix in combinations(job.strategy.get("matrix"))
        ]

    def find(self, shown_name: str) -> tuple[Combination, RunnableJob] | None:
        """Find a job by the name GitHub shows, such as "test (3.12, ubuntu-latest)"."""
        for matrix, job in self.all_runnable:
            if job.name == shown_name:
                return matrix, job
        base, _, suffix = shown_name.partition(" (")
        shown = set(suffix.rstrip(")").split(", "))
        similar = [
            (len(shown & {str(value) for value in matrix.values()}), matrix, job)
            for matrix, job in self.all_runnable
            if base in (job.id, job.name.partition(" (")[0])
        ]
        if not similar:
            return None
        _, matrix, job = max(similar, key=lambda candidate: candidate[0])
        return matrix, job


def parse_workflow(text: str, read: ReadFile = lambda _: None) -> Workflow:
    """Read a workflow. `read` returns another file of the project, or None if it doesn't exist."""
    workflow = Workflow.model_validate(yaml.safe_load(text))
    for job in workflow.jobs.values():
        job.steps = unfold(job.steps, read)
    return workflow


def suite_steps(
    workflows: list[Workflow], failed: Sequence[RunnableJob]
) -> Iterator[tuple[RunnableJob, RunnableStep]]:
    """Find the steps that run a test suite.

    Those in the failed jobs come first, then those with the same version of Python.
    """
    versions = {job.python for job in failed}
    jobs = [job for workflow in workflows for _, job in workflow.all_runnable if job.on_linux]
    for job in [*failed, *sorted(jobs, key=lambda job: job.python not in versions)]:
        for step in job.steps:
            if step.runs_tests:
                yield job, step


def _runs_tests(command: str) -> bool:
    """Tell a test suite from installing its tools, and from other checks such as "tox -e lint"."""
    if INSTALLS.search(command):
        return False
    environments = ENVIRONMENTS.search(command)
    if environments and environments["names"]:
        return TEST_ENVIRONMENT.search(environments["names"]) is not None
    return environments is not None or RUNS_TESTS.search(command) is not None


def _inside(step: Step, context: Context) -> Context | None:
    """Return the values that a step can use, or None if it is skipped."""
    for call in step.calls:
        if not is_true(call.condition, context):
            return None
        context = {**context, "inputs": _filled(call.inputs, context)}
    return context if is_true(step.condition, context) else None


def _runnable_step(number: int, step: Step, context: Context, folder: str) -> RunnableStep:
    env = _filled(step.env, context)
    inner = {**context, "env": {**context["env"], **env}}
    if step.run is not None:
        command: str | None = fill_in_script(step.run, inner)
        shown = (command or "").strip().split("\n")[0]
    else:
        command = as_command(step.uses or "", _filled(step.inputs, inner))
        shown = step.uses or ""
    return RunnableStep(
        number=number,
        label=fill_in(step.name, inner) if step.name else f"Run {shown}",
        command=command,
        script=step.run or "",
        action=step.uses,
        env=inner["env"],
        folder=fill_in(step.folder or folder, inner),
    )


def _filled(values: dict[str, Any], context: Context) -> dict[str, str]:
    return {name: fill_in(_plain(value), context) for name, value in values.items()}


def _plain(value: object) -> str:
    """Write a YAML value as GitHub does, which means lower-case booleans."""
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def _shown_name(job_id: str, job: Job, matrix: Combination, context: Context) -> str:
    name = fill_in(job.name, context) if job.name else job_id
    if not matrix or (job.name and "matrix." in job.name):
        return name
    return f"{name} ({', '.join(_plain(value) for value in matrix.values())})"


def _runner(asked: object, context: Context) -> str:
    """Read `runs-on`, which can be a name or a list with one name."""
    if isinstance(asked, list) and len(asked) == 1:
        asked = asked[0]
    return fill_in(str(asked), context)


def _python(job: Job, context: Context) -> str:
    """The Python version that a setup action asks for, such as "3.12"."""
    for step in job.steps:
        inner = _inside(step, context)
        if inner is not None and step.uses and SETS_UP_PYTHON.match(step.uses):
            asked = fill_in(_plain(step.inputs.get("python-version")), inner)
            version = re.match(r"3\.\d+", asked)
            if version:
                return version.group()
    return DEFAULT_PYTHON
