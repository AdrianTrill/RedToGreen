"""Compares the statistics with published values."""

import pytest

from redtogreen.benchmark.stats import mcnemar, wilson_interval


@pytest.mark.parametrize(
    ("successes", "total", "low", "high"),
    [(15, 50, 0.191, 0.438), (0, 50, 0.0, 0.071), (50, 50, 0.929, 1.0), (1, 10, 0.018, 0.404)],
)
def test_wilson_interval(successes: int, total: int, low: float, high: float) -> None:
    assert wilson_interval(successes, total) == pytest.approx((low, high), abs=0.001)


@pytest.mark.parametrize(
    ("only_first", "only_second", "chance"),
    [(0, 0, 1.0), (5, 5, 1.0), (10, 2, 0.0386), (8, 0, 0.0078)],
)
def test_mcnemar(only_first: int, only_second: int, chance: float) -> None:
    assert mcnemar(only_first, only_second) == pytest.approx(chance, abs=0.0001)
    assert mcnemar(only_second, only_first) == mcnemar(only_first, only_second)
