"""Runs the agent: the model, its tools, and the rules that keep it within its limits."""

from collections.abc import Callable
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ClearToolUsesEdit,
    ContextEditingMiddleware,
    InputAgentState,
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.exceptions import ContextOverflowError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command

from redtogreen.flow import prompts
from redtogreen.flow.budget import CapReachedError, Meter
from redtogreen.flow.state import Proposal, Review, TestProposal
from redtogreen.flow.workbench import ToolInputError, Workbench

LONG_CONVERSATION_TOKENS = 60_000
HURRY_UP_CALLS = 8
REVIEW_CALLS = 30


class _Guard(AgentMiddleware[Any, Any]):
    """Stops the agent at a cap, and turns impossible requests into answers it can learn from."""

    def __init__(self, meter: Meter, finish: BaseTool, reserved_calls: int) -> None:
        super().__init__()
        self._meter = meter
        self._finish = finish
        self._reserved_calls = reserved_calls

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        self._meter.check()
        calls_left = max(1, self._meter.calls_left - self._reserved_calls)
        if calls_left <= HURRY_UP_CALLS or self._meter.time_is_short:
            reminder = HumanMessage(prompts.hurry_up(calls_left, self._meter.seconds_left / 60))
            request = request.override(messages=[*request.messages, reminder])
        if calls_left == 1:
            request = request.override(tools=[self._finish])
        response = handler(request)
        for message in response.result:
            if isinstance(message, AIMessage):
                self._meter.record(message)
        return response

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ) -> ToolMessage | Command[Any]:
        try:
            return handler(request)
        except ToolInputError as error:
            return ToolMessage(str(error), tool_call_id=request.tool_call["id"], status="error")


def work_on_fix(
    model: BaseChatModel, meter: Meter, bench: Workbench, conversation: list[AnyMessage]
) -> tuple[Proposal, list[AnyMessage]]:
    """Continue the conversation until the agent hands in a fix."""
    handed_in: list[Proposal] = []

    def finish(explanation: str, workflow_suggestion: str = "", sandbox_problem: str = "") -> str:
        """Hand in the changes. Explain the cause and the fix in two or three plain sentences."""
        handed_in.append(
            Proposal(
                patch="",
                explanation=explanation,
                workflow_suggestion=workflow_suggestion,
                sandbox_problem=sandbox_problem,
            )
        )
        return "Handed in."

    messages = _converse(model, meter, bench, conversation, prompts.FIX, finish)
    proposal = handed_in[-1] if handed_in else Proposal(patch="", explanation=messages[-1].text)
    return proposal.model_copy(update={"patch": bench.patch()}), messages


def work_on_test(
    model: BaseChatModel, meter: Meter, bench: Workbench, conversation: list[AnyMessage]
) -> tuple[TestProposal, list[AnyMessage]]:
    """Continue the conversation until the agent hands in a failing test for an issue.

    Half of all steps are kept for the fix.
    """
    handed_in: list[tuple[str, str]] = []

    def finish(command: str, explanation: str) -> str:
        """Hand in the test. `command` runs only this test with pytest, and it must fail now.
        Explain in one or two sentences what is wrong in the project."""
        handed_in.append((command, explanation))
        return "Handed in."

    messages = _converse(
        model, meter, bench, conversation, prompts.WRITE_TEST, finish, meter.call_cap // 2
    )
    command, explanation = handed_in[-1] if handed_in else ("", messages[-1].text)
    proposal = TestProposal(patch=bench.patch(), command=command, explanation=explanation)
    return proposal, messages


def work_on_review(
    model: BaseChatModel, meter: Meter, bench: Workbench, task: str
) -> Review | None:
    """Let the agent examine a change. What it does to the files is thrown away."""
    handed_in: list[Review] = []

    def finish(concerns: list[str], can_be_merged: bool) -> str:
        """Hand in the review. Each concern names the file, and says what goes wrong and why. Leave
        the list empty if nothing is wrong. `can_be_merged` tells whether the change solves the
        problem properly and breaks nothing."""
        handed_in.append(Review(concerns=concerns, can_be_merged=can_be_merged))
        return "Handed in."

    reserved_calls = max(0, meter.calls_left - REVIEW_CALLS)
    start: list[AnyMessage] = [HumanMessage(task)]
    _converse(
        model, meter, bench, start, prompts.REVIEW, finish, reserved_calls, can_change_files=False
    )
    return handed_in[-1] if handed_in else None


def _converse(
    model: BaseChatModel,
    meter: Meter,
    bench: Workbench,
    conversation: list[AnyMessage],
    instructions: str,
    finish: Callable[..., str],
    reserved_calls: int = 0,
    can_change_files: bool = True,
) -> list[AnyMessage]:
    hand_in = StructuredTool.from_function(finish, return_direct=True)
    editing: list[Callable[..., Any]] = []
    if can_change_files:
        editing = [bench.replace_text, bench.create_file]
    agent = create_agent(
        model,
        tools=[
            bench.read_file,
            bench.search,
            *editing,
            bench.run_command,
            hand_in,
        ],
        system_prompt=f"{instructions}\n\nCommands start in the project folder, {bench.folder}.",
        middleware=[
            _Guard(meter, hand_in, reserved_calls),
            ContextEditingMiddleware(edits=[ClearToolUsesEdit(trigger=LONG_CONVERSATION_TOKENS)]),
        ],
    )
    messages = conversation
    try:
        while True:
            start = InputAgentState(messages=[*messages])
            for state in agent.stream(start, stream_mode="values"):
                messages = state["messages"]
            handed_in = isinstance(messages[-1], ToolMessage)
            if handed_in or meter.calls_left <= reserved_calls:
                return messages
            # The answer was cut off, or the model only talked about what it wants to do.
            messages = [*messages, HumanMessage(prompts.NO_TOOL_CALLED)]
    except CapReachedError as error:
        error.conversation = messages
        raise
    except ContextOverflowError as error:
        too_long = CapReachedError("The conversation got too long for the model.")
        too_long.conversation = messages
        raise too_long from error
