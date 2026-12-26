"""Finds the kind of failure. The model proposes one, and what really happened can overrule it."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import ValidationError

from redtogreen.flow.budget import Meter
from redtogreen.flow.prompts import CLASSIFY, classification_task
from redtogreen.flow.reproduce import Behavior, Reproduction
from redtogreen.flow.state import Category, Diagnosis, Failure

MAX_TRIES = 3


def classify(
    model: BaseChatModel, meter: Meter, failure: Failure, command: str, reproduction: Reproduction
) -> Diagnosis:
    diagnosis = _ask(model, meter, classification_task(failure, command, reproduction))
    if reproduction.behavior is Behavior.FLAKY:
        return diagnosis.model_copy(update={"category": Category.FLAKY})
    if reproduction.behavior is Behavior.FAILS and diagnosis.category is Category.FLAKY:
        # It failed every single time, so there is something to fix.
        return diagnosis.model_copy(update={"category": Category.CODE_BUG})
    return diagnosis


def _ask(model: BaseChatModel, meter: Meter, task: str) -> Diagnosis:
    """Ask for a tool call, and ask again if the answer can't be read."""
    messages = [SystemMessage(CLASSIFY), HumanMessage(task)]
    for _ in range(MAX_TRIES):
        meter.check()
        answer = model.bind_tools([Diagnosis]).invoke(messages)
        if isinstance(answer, AIMessage):
            meter.record(answer)
            try:
                return Diagnosis.model_validate(answer.tool_calls[0]["args"])
            except (IndexError, ValidationError):
                pass
        messages = [*messages[:2], HumanMessage("Answer by calling the Diagnosis tool.")]
    return Diagnosis(category=Category.CODE_BUG, cause="The model gave no usable diagnosis.")
