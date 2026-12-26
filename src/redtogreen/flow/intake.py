"""Turns the logs of failed jobs into problems to work on."""

from collections.abc import Mapping

from redtogreen.flow.state import Problem
from redtogreen.flow.text import excerpt
from redtogreen.github.logs import failed_step
from redtogreen.github.workflow import Workflow

MAX_LOG = 100_000


def find_problems(workflow: Workflow, logs: Mapping[str, str]) -> list[Problem]:
    """Match each failed job to its failed step. `logs` maps the shown job names to their logs.

    The versions of a matrix job mostly fail for the same reason, so only the first is used. CI
    checks all of them again in the pull request.
    """
    problems: dict[str, Problem] = {}
    for shown_name, log in logs.items():
        found = workflow.find(shown_name)
        if found is None:
            continue
        _, job = found
        failed = failed_step(log, job)
        if failed is None or not job.on_linux or job.id in problems:
            continue
        step, part = failed
        problems[job.id] = Problem(job=job, step=step, log=excerpt(part, MAX_LOG))
    return list(problems.values())
