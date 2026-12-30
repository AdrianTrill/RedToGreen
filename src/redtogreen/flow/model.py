"""Connects to the language model."""

import json
from typing import Any
from urllib.request import urlopen

from langchain_core.language_models import LanguageModelInput
from langchain_core.outputs import ChatResult
from langchain_openai import ChatOpenAI
from openai import BaseModel

from redtogreen.settings import OLLAMA, SMALL_MODEL, Settings

SMALL_ANSWER_TOKENS = 1_500
"""A short explanation and a few edits. If a small model needs more, it is repeating itself."""
MAX_ANSWER_TOKENS = 64_000
"""Includes the model's thoughts, which can be much longer than what it says in the end."""
THOUGHTS = "reasoning_content"


class ChatModel(ChatOpenAI):
    """Sends the model's thoughts back with the conversation. ChatOpenAI alone drops them.

    Without them, the agent has to work out everything again at every step.
    """

    def _create_chat_result(
        self, response: dict[str, Any] | BaseModel, generation_info: dict[str, Any] | None = None
    ) -> ChatResult:
        result = super()._create_chat_result(response, generation_info)
        data = response if isinstance(response, dict) else response.model_dump()
        for generation, choice in zip(result.generations, data["choices"], strict=True):
            if thoughts := choice["message"].get(THOUGHTS):
                generation.message.additional_kwargs[THOUGHTS] = thoughts
        return result

    def _get_request_payload(
        self, input_: LanguageModelInput, *, stop: list[str] | None = None, **kwargs: object
    ) -> dict[str, Any]:
        payload: dict[str, Any] = super()._get_request_payload(input_, stop=stop, **kwargs)
        messages = self._convert_input(input_).to_messages()
        for message, sent in zip(messages, payload["messages"], strict=True):
            if thoughts := message.additional_kwargs.get(THOUGHTS):
                sent[THOUGHTS] = thoughts
        return payload


def connect(settings: Settings) -> ChatModel:
    small = settings.uses_small_model
    # Not every compatible provider knows the newer name that langchain-openai would send.
    limits: dict[str, object] = {"max_tokens": SMALL_ANSWER_TOKENS if small else MAX_ANSWER_TOKENS}
    if small:
        limits["reasoning_effort"] = "none"
    return ChatModel(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        temperature=0,
        timeout=900,
        # Enough for about a minute without a connection.
        max_retries=10,
        use_responses_api=False,
        extra_body=limits,
    )


def missing_small_model() -> str:
    """Say what is needed before the small model can work, or nothing if it is ready."""
    try:
        with urlopen(OLLAMA.replace("/v1", "/api/tags"), timeout=5) as answer:
            names = {model["name"].partition(":")[0] for model in json.load(answer)["models"]}
    except OSError:
        return "No key is set in .env, so RedToGreen needs Ollama. Install it and start it first."
    if SMALL_MODEL not in names:
        return f"Create the small model once: ollama create {SMALL_MODEL} -f small-model/Modelfile"
    return ""
