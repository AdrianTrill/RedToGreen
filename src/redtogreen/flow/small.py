"""Does the work of the agent if only a small model is there, which runs on the user's own computer.

A small model gets lost in long conversations, and its judgment is weak. So plain code finds the
kind of failure and lets the project's own tools repair what they can. The model only answers short
questions about the rest.
"""

import re

from unidiff.patch import PatchSet

from redtogreen.flow.budget import Meter
from redtogreen.flow.formatters import run_formatters
from redtogreen.flow.job import error_lines
from redtogreen.flow.questions import ask_for_fix
from redtogreen.flow.reproduce import Behavior
from redtogreen.flow.services import Services, limits_for
from redtogreen.flow.state import Category, Diagnosis, Problem, Proposal, State
from redtogreen.github.workflow import INSTALLS

MAX_TIDIED_FILES = 20
"""If a tool changes more than this, it probably has another version than in CI."""
END_OF_LOG = 2_000
CHECKERS = re.compile(
    r"\b(black|isort|ruff|flake8|pylint|pyflakes|pycodestyle|yapf|autopep8|codespell|typos|mypy"
    r"|pyright|pre-commit)\b|\b(lint|format|style)",
    re.IGNORECASE,
)
OUTSIDE = re.compile(
    r"connection (refused|reset|timed out)|could not resolve host|name resolution"
    r"|\b50[234] (bad gateway|service (temporarily )?unavailable|gateway time)",
    re.IGNORECASE,
)


def diagnose(problem: Problem) -> Diagnosis:
    """Find the kind of failure by rules. The model explains the cause later, with its fix."""
    command = problem.step.command or problem.step.label
    reproduction = problem.reproduction
    if reproduction and reproduction.behavior is Behavior.FLAKY:
        category = Category.FLAKY
    elif OUTSIDE.search(problem.log[-END_OF_LOG:]):
        category = Category.INFRASTRUCTURE
    elif INSTALLS.search(command):
        category = Category.DEPENDENCY
    elif CHECKERS.search(command):
        category = Category.LINT
    else:
        category = Category.CODE_BUG
    return Diagnosis(category=category, cause="", same_failure=_is_same_failure(problem))


def find_fix(state: State, services: Services, meter: Meter) -> Proposal:
    """Try the project's own tools first, and then ask the model."""
    repo, problems = services.repo(state), state.fixable
    linting = [p for p in problems if p.diagnosis and p.diagnosis.category is Category.LINT]
    if linting and not state.proposals:
        patch, _ = run_formatters(services, repo, linting, limits_for(meter))
        if 0 < len(PatchSet(patch)) <= MAX_TIDIED_FILES:
            return Proposal(patch=patch, explanation="The project's own tools repaired this.")
    rejected = (
        (state.proposal, state.verification) if state.proposal and state.verification else None
    )
    return ask_for_fix(services.model, meter, repo, problems, rejected)


def _is_same_failure(problem: Problem) -> bool:
    """Compare the errors in the log from CI with those in the sandbox."""
    reproduction = problem.reproduction
    if reproduction is None or reproduction.failed_tests:
        # Named tests are compared one by one already.
        return True
    reported = error_lines(problem.log)
    return not reported or bool(reported & error_lines(reproduction.example.result.output))
