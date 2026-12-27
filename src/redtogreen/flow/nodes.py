"""The steps of a run. Each one reads the state and returns what changed."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import yaml
from docker import DockerClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langgraph.types import interrupt
from pydantic import ValidationError

from redtogreen.flow import classify as classification
from redtogreen.flow import prompts
from redtogreen.flow import verify as verification
from redtogreen.flow.budget import Meter, Prices
from redtogreen.flow.fix import work_on_fix
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import run_step
from redtogreen.flow.reproduce import reproduce as reproduce_step
from redtogreen.flow.reproduce import run_until
from redtogreen.flow.state import (
    NOTHING_TO_FIX,
    CiResult,
    Outcome,
    Problem,
    PullRequest,
    State,
    Suite,
)
from redtogreen.flow.workbench import Workbench
from redtogreen.github.workflow import FOLDER, Workflow, parse_workflow, suite_steps
from redtogreen.gitrepo import ORIGINAL, GitRepo
from redtogreen.sandbox import Limits, Sources, open_sandbox
from redtogreen.settings import Caps

MAX_PROPOSALS = 3

Update = dict[str, object]


class Publisher(Protocol):
    """Brings results to GitHub."""

    def publish(self, state: State) -> PullRequest:
        """Open a draft pull request, or add another commit to the one that is open."""

    def comment(self, state: State) -> None:
        """Explain why there is no fix, or why there won't be another attempt."""


@dataclass(frozen=True)
class Services:
    docker: DockerClient
    model: BaseChatModel
    prices: Prices
    caps: Caps
    repos: Path
    publisher: Publisher | None = None

    @property
    def hooks(self) -> Path:
        return self.repos / "hooks"

    def repo(self, commit: str) -> GitRepo:
        return GitRepo(self.repos / f"{commit}.git")


def reproduce(state: State, services: Services, meter: Meter) -> Update:
    if not state.problems:
        return {"outcome": Outcome.NOT_REPRODUCED}
    repo = services.repo(state.commit)
    sources = with_hooks(repo, ORIGINAL, services.hooks)
    problems: list[Problem] = []
    for problem in state.problems:
        meter.check()
        if problem.step.command is not None:
            result = reproduce_step(
                services.docker, sources, problem.job, problem.step, problem.log, _limits(meter)
            )
            problem = problem.model_copy(update={"reproduction": result})
        problems.append(problem)
    return {"problems": problems, "suite": _first_suite(services, repo, sources, problems, meter)}


def _first_suite(
    services: Services, repo: GitRepo, sources: Sources, problems: list[Problem], meter: Meter
) -> Suite | None:
    """Run the full test suite before any change, unless a failed job just did."""
    jobs = {problem.job.id: problem for problem in problems}
    found = next(suite_steps(_workflows(repo), preferred=list(jobs)), None)
    if found is None:
        return None
    job, step = found
    problem = jobs.get(job.id)
    if problem and problem.reproduction:
        job = problem.job
        reproduction = problem.reproduction
        runs = [*reproduction.setup, reproduction.example, *reproduction.later]
        before = next(run for run in runs if run.step == step.label)
    else:
        meter.check()
        before = run_until(services.docker, sources, job, step, _limits(meter))
    return Suite(job=job, step=step, before=before)


def _workflows(repo: GitRepo) -> list[Workflow]:
    """Read every workflow of the project, skipping files that can't be understood."""
    workflows: list[Workflow] = []
    for path in repo.list_folder(FOLDER):
        if path.endswith((".yml", ".yaml")):
            try:
                workflows.append(parse_workflow(repo.read(path)))
            except (yaml.YAMLError, ValidationError):
                continue
    return workflows


def classify(state: State, services: Services, meter: Meter) -> Update:
    problems = [
        problem.model_copy(
            update={"diagnosis": classification.classify(services.model, meter, problem)}
        )
        for problem in state.problems
    ]
    if any(problem.can_be_fixed for problem in problems):
        return {"problems": problems}
    reported = any(
        problem.diagnosis and problem.diagnosis.category in NOTHING_TO_FIX for problem in problems
    )
    outcome = Outcome.REPORTED if reported else Outcome.NOT_REPRODUCED
    return {"problems": problems, "outcome": outcome}


def fix(state: State, services: Services, meter: Meter) -> Update:
    limits = _limits(meter)
    sources = with_hooks(services.repo(state.commit), ORIGINAL, services.hooks)
    python = state.fixable[0].job.python
    with open_sandbox(services.docker, sources, python=python, limits=limits) as sandbox:
        for problem in state.fixable:
            for step in problem.job.steps:
                if step.command is not None and step.number < problem.step.number:
                    run_step(sandbox, step, limits.command_seconds)
        bench = Workbench(sandbox, meter, state.proposal.patch if state.proposal else "")
        proposal, conversation = work_on_fix(
            services.model,
            meter,
            bench,
            state.conversation or [HumanMessage(prompts.fix_task(state.fixable))],
        )
    update: Update = {
        "proposal": proposal,
        "conversation": conversation,
        "proposals": state.proposals + 1,
    }
    if not proposal.patch.strip():
        suggested = bool(proposal.workflow_suggestion.strip())
        update["outcome"] = Outcome.SUGGESTED if suggested else Outcome.GAVE_UP
        update["note"] = "" if suggested else "The agent proposed no change."
    return update


def verify(state: State, services: Services, meter: Meter) -> Update:
    result = verification.verify(
        services.docker,
        services.repo(state.commit),
        state.fixable,
        state.suite,
        state.proposal.patch if state.proposal else "",
        _limits(meter),
        services.hooks,
    )
    update: Update = {"verification": result}
    if not result.verdict.rejections:
        update["outcome"] = Outcome.FIXED
    elif state.proposals >= MAX_PROPOSALS:
        update["outcome"] = Outcome.GAVE_UP
        update["note"] = f"None of its {state.proposals} patches passed the checks."
    else:
        answer = HumanMessage(prompts.rejection(result))
        update["conversation"] = [*state.conversation, answer]
    return update


def publish(state: State, services: Services, meter: Meter) -> Update:
    return {"pull_request": _publisher(services).publish(state)}


def wait_for_ci(state: State, services: Services, meter: Meter) -> Update:
    """Pause the run. The server continues it when CI has finished on the pull request."""
    result = CiResult.model_validate(interrupt("Waiting for CI on the pull request"))
    if result.status == "passed":
        return {"note": "CI passed."}
    if result.status == "missing":
        return {"note": "CI didn't run on this pull request."}
    if state.ci_failures:
        return {
            "outcome": Outcome.GAVE_UP,
            "note": "CI still fails after a second attempt, so a person has to take over.",
        }
    answer = HumanMessage(prompts.ci_failed(result.logs))
    return {
        "outcome": None,
        "ci_failures": 1,
        "proposals": 0,
        "conversation": [*state.conversation, answer],
    }


def comment(state: State, services: Services, meter: Meter) -> Update:
    _publisher(services).comment(state)
    return {}


def _publisher(services: Services) -> Publisher:
    if services.publisher is None:
        raise RuntimeError("This run has no access to GitHub")
    return services.publisher


def _limits(meter: Meter) -> Limits:
    """Keep every sandbox within the time that is left."""
    defaults = Limits()
    seconds = max(1, meter.seconds_left)
    return Limits(
        command_seconds=min(defaults.command_seconds, seconds),
        lifetime_seconds=int(min(defaults.lifetime_seconds, seconds + 60)),
    )
