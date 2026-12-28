"""Keeps a run within its caps."""

import time
from collections.abc import Sequence

from langchain_core.messages import AIMessage, AnyMessage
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

    conversation: Sequence[AnyMessage] = ()
    """What the agent had done until then."""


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

    @property
    def time_is_short(self) -> bool:
        """The last quarter of the time is needed to check a fix."""
        return self.seconds_left < self._caps.minutes * 60 / 4

    @property
    def call_cap(self) -> int:
        return self._caps.model_calls

    @property
    def calls_left(self) -> int:
        """The number of model calls that the caps still allow, judging by the cost so far."""
        by_count = self._caps.model_calls - self._spent.model_calls
        if not self._spent.cost_usd:
            return by_count
        cost_per_call = self._spent.cost_usd / self._spent.model_calls
        by_cost = (self._caps.cost_usd - self._spent.cost_usd) / cost_per_call
        return min(by_count, int(by_cost))

    def check(self) -> None:
        """Stop the run if a cap is reached. Called before every use of the model."""
        self.check_time()
        if self._spent.model_calls >= self._caps.model_calls:
            raise CapReachedError(f"It reached the cap of {self._caps.model_calls} model calls.")
        if self._spent.cost_usd >= self._caps.cost_usd:
            raise CapReachedError(f"It reached the cap of ${self._caps.cost_usd:.2f}.")

    def check_time(self) -> None:
        """Stop the run if its time is up. Everything else that isn't the model only takes time."""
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
