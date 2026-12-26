"""Lets the agent work on a fix."""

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
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.types import Command

from redtogreen.flow.budget import Meter
from redtogreen.flow.prompts import FIX
from redtogreen.flow.state import Proposal
from redtogreen.flow.workbench import ToolInputError, Workbench

LONG_CONVERSATION_TOKENS = 60_000


class _Guard(AgentMiddleware[Any, Any]):
    """Stops the agent at a cap, and turns impossible requests into answers it can learn from."""

    def __init__(self, meter: Meter) -> None:
        super().__init__()
        self._meter = meter

    def wrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], ModelResponse[Any]],
    ) -> ModelResponse[Any]:
        self._meter.check()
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
    """Continue the conversation until the agent hands in a proposal."""
    handed_in: list[tuple[str, str]] = []

    def finish(explanation: str, workflow_suggestion: str = "") -> str:
        """Hand in the changes. Explain the cause and the fix in two or three plain sentences."""
        handed_in.append((explanation, workflow_suggestion))
        return "Handed in."

    agent = create_agent(
        model,
        tools=[
            bench.read_file,
            bench.search,
            bench.replace_text,
            bench.create_file,
            bench.run_command,
            StructuredTool.from_function(finish, return_direct=True),
        ],
        system_prompt=FIX,
        middleware=[
            _Guard(meter),
            ContextEditingMiddleware(edits=[ClearToolUsesEdit(trigger=LONG_CONVERSATION_TOKENS)]),
        ],
    )
    answer = agent.invoke(InputAgentState(messages=[*conversation]))
    messages: list[AnyMessage] = answer["messages"]
    explanation, suggestion = handed_in[-1] if handed_in else (messages[-1].text, "")
    proposal = Proposal(
        patch=bench.patch(), explanation=explanation, workflow_suggestion=suggestion
    )
    return proposal, messages
