"""Keeps a run within its caps."""

import time

from langchain_core.messages import AIMessage
from pydantic import BaseModel

from redtogreen.settings import Caps


class Prices(BaseModel):
    """US dollars per million tokens."""

    input: float
    output: float


class Spent(BaseModel):
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0
    seconds: float = 0


class CapReachedError(Exception):
    """The run used up its steps, its time or its money."""


class Meter:
    """Adds up what a run uses, continuing from what earlier steps already spent."""

    def __init__(self, caps: Caps, prices: Prices, spent: Spent) -> None:
        self._caps = caps
        self._prices = prices
        self._spent = spent.model_copy()
        self._started = time.monotonic()

    @property
    def spent(self) -> Spent:
        seconds = self._spent.seconds + time.monotonic() - self._started
        return self._spent.model_copy(update={"seconds": seconds})

    @property
    def seconds_left(self) -> float:
        return self._caps.minutes * 60 - self.spent.seconds

    def check(self) -> None:
        """Stop the run if a cap is reached. Called before everything that costs time or money."""
        if self._spent.model_calls >= self._caps.model_calls:
            raise CapReachedError(f"It reached the cap of {self._caps.model_calls} model calls.")
        if self._spent.cost_usd >= self._caps.cost_usd:
            raise CapReachedError(f"It reached the cap of ${self._caps.cost_usd:.2f}.")
        if self.seconds_left <= 0:
            raise CapReachedError(f"It reached the cap of {self._caps.minutes:g} minutes.")

    def record(self, answer: AIMessage) -> None:
        usage = answer.usage_metadata
        tokens_in = usage["input_tokens"] if usage else 0
        tokens_out = usage["output_tokens"] if usage else 0
        estimate = (tokens_in * self._prices.input + tokens_out * self._prices.output) / 1e6
        reported = (answer.response_metadata.get("token_usage") or {}).get("cost")
        self._spent.model_calls += 1
        self._spent.input_tokens += tokens_in
        self._spent.output_tokens += tokens_out
        self._spent.cost_usd += estimate if reported is None else float(reported)
