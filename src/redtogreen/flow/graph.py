"""The whole run as a graph: reproduce, classify, fix, verify.

LangGraph saves the state after every node, so a run can continue after a restart.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from docker import DockerClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from redtogreen.flow import classify as classification
from redtogreen.flow import prompts, reproduce, verify
from redtogreen.flow.budget import CapReachedError, Meter, Prices
from redtogreen.flow.fix import work_on_fix
from redtogreen.flow.job import run_step
from redtogreen.flow.reproduce import Behavior, Reproduction
from redtogreen.flow.state import Category, Diagnosis, Failure, Outcome, Proposal, State
from redtogreen.flow.workbench import Workbench
from redtogreen.github.workflow import Workflow, parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, open_sandbox
from redtogreen.settings import Caps

MAX_PROPOSALS = 3
NOTHING_TO_FIX = {Category.FLAKY, Category.INFRASTRUCTURE}

Update = dict[str, object]


@dataclass(frozen=True)
class Services:
    docker: DockerClient
    model: BaseChatModel
    prices: Prices
    caps: Caps
    repos: Path

    def repo(self, failure: Failure) -> GitRepo:
        return GitRepo.open(self.repos / f"{failure.commit}.git", failure.source, failure.commit)


Node = Callable[[State, Services, Meter], Update]


class _GraphNode(Protocol):
    def __call__(self, state: State, *, runtime: Runtime[Services]) -> Update: ...


Graph = CompiledStateGraph[State, Services, State, State]


def build_graph(checkpointer: BaseCheckpointSaver[str] | None = None) -> Graph:
    graph = StateGraph(State, context_schema=Services)
    graph.add_node("reproduce", _metered(_reproduce))
    graph.add_node("classify", _metered(_classify))
    graph.add_node("fix", _metered(_fix))
    graph.add_node("verify", _metered(_verify))
    graph.add_edge(START, "reproduce")
    graph.add_conditional_edges("reproduce", _unless_done("classify"), ["classify", END])
    graph.add_conditional_edges("classify", _unless_done("fix"), ["fix", END])
    graph.add_conditional_edges("fix", _unless_done("verify"), ["verify", END])
    graph.add_conditional_edges("verify", _unless_done("fix"), ["fix", END])
    return graph.compile(checkpointer=checkpointer)


def _unless_done(next_node: str) -> Callable[[State], str]:
    return lambda state: END if state.outcome else next_node


def _metered(node: Node) -> _GraphNode:
    """Give a node a meter, save what it spent, and end the run if it reaches a cap."""

    def run(state: State, *, runtime: Runtime[Services]) -> Update:
        services = runtime.context
        meter = Meter(services.caps, services.prices, state.spent)
        try:
            meter.check()
            update = node(state, services, meter)
        except CapReachedError as error:
            update = {"outcome": Outcome.CAPPED, "note": str(error)}
        return {**update, "spent": meter.spent}

    return run


def _reproduce(state: State, services: Services, meter: Meter) -> Update:
    failure = state.failure
    repo = services.repo(failure)
    return {
        "reproduction": reproduce.reproduce(
            services.docker,
            repo.archive(),
            _workflow(repo, failure),
            failure.job,
            failure.step,
            failure.log,
            _limits(meter),
        )
    }


def _classify(state: State, services: Services, meter: Meter) -> Update:
    reproduction, command = _known(state.reproduction), _command(state, services)
    diagnosis = classification.classify(services.model, meter, state.failure, command, reproduction)
    if diagnosis.category in NOTHING_TO_FIX:
        return {"diagnosis": diagnosis, "outcome": Outcome.REPORTED}
    if reproduction.behavior is Behavior.PASSES or not diagnosis.same_failure:
        return {"diagnosis": diagnosis, "outcome": Outcome.NOT_REPRODUCED}
    return {"diagnosis": diagnosis}


def _fix(state: State, services: Services, meter: Meter) -> Update:
    failure = state.failure
    repo = services.repo(failure)
    workflow = _workflow(repo, failure)
    job, limits = workflow.jobs[failure.job], _limits(meter)
    task = prompts.fix_task(
        failure,
        _command(state, services),
        _known(state.reproduction),
        _known(state.diagnosis),
    )
    with open_sandbox(services.docker, repo.archive(), python=job.python, limits=limits) as sandbox:
        for step in job.steps:
            if step.label == failure.step:
                break
            if step.run:
                run_step(sandbox, workflow, job, step, limits.command_seconds)
        bench = Workbench(sandbox, meter, state.proposal.patch if state.proposal else "")
        proposal, conversation = work_on_fix(
            services.model, meter, bench, state.conversation or [HumanMessage(task)]
        )
    update: Update = {
        "proposal": proposal,
        "conversation": conversation,
        "proposals": state.proposals + 1,
    }
    if not proposal.patch.strip():
        suggested = bool(proposal.workflow_suggestion.strip())
        update["outcome"] = Outcome.SUGGESTED if suggested else Outcome.GAVE_UP
        update["note"] = "The agent proposed no change."
    return update


def _verify(state: State, services: Services, meter: Meter) -> Update:
    failure, proposal = state.failure, _known(state.proposal)
    repo = services.repo(failure)
    verification = verify.verify(
        services.docker,
        repo,
        _workflow(repo, failure),
        failure,
        _known(state.reproduction),
        proposal.patch,
        _limits(meter),
    )
    update: Update = {"verification": verification}
    if not verification.verdict.rejections:
        update["outcome"] = Outcome.FIXED
    elif state.proposals >= MAX_PROPOSALS:
        update["outcome"] = Outcome.GAVE_UP
        update["note"] = f"None of its {state.proposals} patches passed the checks."
    else:
        answer = HumanMessage(prompts.rejection(verification))
        update["conversation"] = [*state.conversation, answer]
    return update


def _known[T: (Reproduction, Diagnosis, Proposal)](value: T | None) -> T:
    if value is None:
        raise RuntimeError("The graph ran its nodes in the wrong order")
    return value


def _workflow(repo: GitRepo, failure: Failure) -> Workflow:
    return parse_workflow(repo.read(failure.workflow))


def _command(state: State, services: Services) -> str:
    workflow = _workflow(services.repo(state.failure), state.failure)
    steps = workflow.jobs[state.failure.job].steps
    return next(step.run or "" for step in steps if step.label == state.failure.step)


def _limits(meter: Meter) -> Limits:
    """Keep every sandbox within the time that is left."""
    defaults = Limits()
    seconds = max(1, meter.seconds_left)
    return Limits(
        command_seconds=min(defaults.command_seconds, seconds),
        lifetime_seconds=int(min(defaults.lifetime_seconds, seconds + 60)),
    )
