"""Connects to the language model."""

from langchain_openai import ChatOpenAI

from redtogreen.settings import Settings

MAX_ANSWER_TOKENS = 8_000


def connect(settings: Settings) -> ChatOpenAI:
    return ChatOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        temperature=0,
        timeout=180,
        max_retries=4,
        use_responses_api=False,
        # Not every compatible provider knows the newer name that langchain-openai would send.
        extra_body={"max_tokens": MAX_ANSWER_TOKENS},
    )
