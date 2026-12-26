"""Reads GitHub Actions workflow files, to find the command behind a failed step."""

import re

import yaml
from pydantic import BaseModel, Field

DEFAULT_PYTHON = "3.12"

RUNS_TESTS = re.compile(r"\b(pytest|py\.test|unittest|tox|nox)\b|\bmake\s+\S*test")
INSTALLS = re.compile(r"\binstall\b|\buv\s+(add|sync)\b")

Scalar = str | bool | int | float


class Step(BaseModel):
    name: str | None = None
    run: str | None = None
    uses: str | None = None
    inputs: dict[str, Scalar | None] = Field(default_factory=dict, alias="with")
    env: dict[str, Scalar] = Field(default_factory=dict)
    folder: str | None = Field(default=None, alias="working-directory")

    @property
    def label(self) -> str:
        """The name GitHub shows for this step."""
        if self.name:
            return self.name
        action = self.run.strip().splitlines()[0] if self.run else self.uses
        return f"Run {action}"

    @property
    def runs_tests(self) -> bool:
        lines = (self.run or "").splitlines()
        return any(RUNS_TESTS.search(line) and not INSTALLS.search(line) for line in lines)


class Job(BaseModel):
    name: str | None = None
    env: dict[str, Scalar] = Field(default_factory=dict)
    steps: list[Step] = Field(default_factory=list)

    @property
    def python(self) -> str:
        """The Python version asked for in actions/setup-python, such as "3.12"."""
        for step in self.steps:
            if step.uses and step.uses.startswith("actions/setup-python@"):
                version = re.match(r"3\.\d+", str(step.inputs.get("python-version")))
                if version:
                    return version.group()
        return DEFAULT_PYTHON


class Workflow(BaseModel):
    env: dict[str, Scalar] = Field(default_factory=dict)
    jobs: dict[str, Job]

    def find_test_step(self, preferred_job: str) -> tuple[str, str] | None:
        """Return the job and step that run the test suite, from the preferred job if possible."""
        for job_id in sorted(self.jobs, key=lambda job_id: job_id != preferred_job):
            for step in self.jobs[job_id].steps:
                if step.runs_tests:
                    return job_id, step.label
        return None


def parse_workflow(text: str) -> Workflow:
    return Workflow.model_validate(yaml.safe_load(text))
