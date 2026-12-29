"""A stand-in for the language model that plays back prepared answers."""

from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from pydantic import Field

from redtogreen.flow import prompts

TOKENS_PER_ANSWER = 1_000


class ScriptedModel(BaseChatModel):
    answers: list[Any]
    """Messages, or errors to raise. When they are used up, it approves every review, and fails if
    it is asked anything else."""
    asked: list[list[BaseMessage]] = Field(default_factory=list)
    offered: list[list[str]] = Field(default_factory=list)
    """The names of the tools that it could use for each answer."""

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(
        self, tools: Sequence[dict[str, Any] | type | Any | BaseTool], **kwargs: object
    ) -> Runnable[Any, AIMessage]:
        self.offered.append(
            [getattr(tool, "name", getattr(tool, "__name__", "")) for tool in tools]
        )
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: object = None,
        run_manager: object = None,
        **_: object,
    ) -> ChatResult:
        self.asked.append(messages)
        is_review = prompts.REVIEW in messages[0].text
        answer = APPROVE if is_review and not self.answers else self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        calls = [{**tool_call, "id": uuid4().hex} for tool_call in answer.tool_calls]
        # A repeated ID would count as an edit of the earlier message.
        fresh = answer.model_copy(update={"id": None, "tool_calls": calls})
        return ChatResult(generations=[ChatGeneration(message=fresh)])


def call(tool: str, **arguments: object) -> AIMessage:
    """An answer that calls a tool."""
    return AIMessage(
        content="",
        tool_calls=[{"name": tool, "args": arguments, "id": None}],
        usage_metadata={
            "input_tokens": TOKENS_PER_ANSWER,
            "output_tokens": 0,
            "total_tokens": TOKENS_PER_ANSWER,
        },
    )


def diagnose(category: str, same_failure: bool = True) -> AIMessage:
    return call("Diagnosis", category=category, cause="Because.", same_failure=same_failure)


def review(*concerns: str) -> AIMessage:
    return call("finish", concerns=list(concerns), can_be_merged=not concerns)


FINISH = call("finish", explanation="Fixed it.")
APPROVE = review()
