"""Connects the steps of a run.

LangGraph saves the state after every step. So a run can wait for hours until CI has finished, and
it survives a restart.
"""

import logging
from collections.abc import Callable
from typing import Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from redtogreen.flow import nodes
from redtogreen.flow.budget import CapReachedError, Meter
from redtogreen.flow.issue import write_test
from redtogreen.flow.progress import describe
from redtogreen.flow.services import Services
from redtogreen.flow.state import Outcome, State, Update
from redtogreen.sandbox import SandboxStoppedError

log = logging.getLogger(__name__)

Node = Callable[[State, Services, Meter], Update]
Graph = CompiledStateGraph[State, Services, State, State]


class _GraphNode(Protocol):
    def __call__(self, state: State, *, runtime: Runtime[Services]) -> Update: ...


def build_graph(checkpointer: BaseCheckpointSaver[str] | None = None) -> Graph:
    """Find and check a fix, without publishing anything."""
    graph = _find_a_fix(after_fix=END, without_fix=END)
    return graph.compile(checkpointer=checkpointer)


def build_app_graph(checkpointer: BaseCheckpointSaver[str]) -> Graph:
    """Find a fix, open a pull request, and try once more if CI fails there."""
    graph = _find_a_fix(after_fix="publish", without_fix="comment")
    graph.add_node("publish", _within_caps(nodes.publish, check=False))
    graph.add_node("wait_for_ci", _within_caps(nodes.wait_for_ci, check=False))
    graph.add_node("comment", _within_caps(nodes.comment, check=False))
    graph.add_edge("publish", "wait_for_ci")
    graph.add_conditional_edges(
        "wait_for_ci", _route(next_node="fix", after_fix=END, without_fix="comment")
    )
    graph.add_edge("comment", END)
    return graph.compile(checkpointer=checkpointer)


def _find_a_fix(after_fix: str, without_fix: str) -> StateGraph[State, Services]:
    graph = StateGraph(State, context_schema=Services)
    graph.add_node("reproduce", _within_caps(nodes.reproduce))
    graph.add_node("classify", _within_caps(nodes.classify))
    graph.add_node("fix", _within_caps(nodes.fix))
    graph.add_node("verify", _within_caps(nodes.verify))
    graph.add_node("review", _within_caps(nodes.review, check=False))
    graph.add_node("write_test", _within_caps(write_test))
    graph.add_conditional_edges(
        START,
        lambda state: "write_test" if state.issue else "reproduce",
        ["write_test", "reproduce"],
    )
    graph.add_conditional_edges(
        "write_test",
        lambda state: without_fix if state.outcome else "fix" if state.problems else "write_test",
    )
    for node, next_node in (("reproduce", "classify"), ("classify", "fix")):
        graph.add_conditional_edges(node, _route(next_node, after_fix, without_fix))
    graph.add_conditional_edges("fix", _route("verify", "review", without_fix))
    graph.add_conditional_edges("verify", _route("fix", "review", without_fix))
    graph.add_conditional_edges("review", _route("fix", after_fix, without_fix))
    return graph


def _route(next_node: str, after_fix: str, without_fix: str) -> Callable[[State], str]:
    def route(state: State) -> str:
        if state.outcome is None:
            return next_node
        return after_fix if state.outcome is Outcome.FIXED else without_fix

    return route


def _within_caps(node: Node, check: bool = True) -> _GraphNode:
    """Give a step a meter, save what it spent, and end the run if it reaches a cap.

    Steps that only talk to GitHub skip the check, so that a finished fix still gets published.
    """

    def run(state: State, *, runtime: Runtime[Services]) -> Update:
        services = runtime.context
        meter = Meter(services.caps, services.prices, state.spent)
        try:
            if check:
                meter.check_time()
            update = node(state, services, meter)
        except CapReachedError as error:
            update = {"outcome": Outcome.CAPPED, "note": str(error)}
            if error.conversation:
                update["conversation"] = list(error.conversation)
        except SandboxStoppedError as error:
            update = {"outcome": Outcome.CAPPED, "note": str(error)}
        if state.accepted and update.get("outcome") not in (None, Outcome.FIXED):
            update.update(nodes.keep_accepted(state.accepted))
        update["spent"] = meter.spent
        log.info(describe(node.__name__, state.model_copy(update=update)))
        return update

    return run
