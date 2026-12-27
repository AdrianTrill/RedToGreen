"""Checks what is sent to the model's server."""

from typing import Any

from fastapi import FastAPI, Request
from langchain_core.messages import HumanMessage
from pydantic import SecretStr

from redtogreen.flow.model import connect
from redtogreen.settings import Settings
from tests.fake_github import serve


def test_thoughts_are_sent_back_with_the_conversation() -> None:
    app = FastAPI()
    received: list[dict[str, Any]] = []

    @app.post("/chat/completions")
    async def answer(request: Request) -> dict[str, Any]:
        received.append(await request.json())
        message = {"role": "assistant", "content": "Look", "reasoning_content": "It must be a.py."}
        choice = {"index": 0, "finish_reason": "stop", "message": message}
        return {"id": "1", "object": "chat.completion", "model": "m", "choices": [choice]}

    with serve(app) as address:
        model = connect(
            Settings(
                llm_base_url=address,
                llm_api_key=SecretStr("key"),
                llm_model="m",
                llm_input_price=0,
                llm_output_price=0,
            )
        )
        question = HumanMessage("Where is the bug?")
        model.invoke([question, model.invoke([question])])

    assert "reasoning_content" not in received[1]["messages"][0]
    assert received[1]["messages"][1]["reasoning_content"] == "It must be a.py."
