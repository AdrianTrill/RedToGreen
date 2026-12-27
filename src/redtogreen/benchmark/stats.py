"""The statistics behind the results. They are short enough to check by hand."""

from math import comb, sqrt

Z95 = 1.959964


def wilson_interval(successes: int, total: int) -> tuple[float, float]:
    """Return the 95% confidence interval of a success rate, by Wilson's method.

    Unlike the simple formula, it stays correct for small samples and for rates near 0 or 1.
    """
    if total == 0:
        return 0.0, 1.0
    rate, spread = successes / total, Z95**2 / total
    center = (rate + spread / 2) / (1 + spread)
    margin = Z95 * sqrt(rate * (1 - rate) / total + spread / (4 * total)) / (1 + spread)
    return max(0.0, center - margin), min(1.0, center + margin)


def mcnemar(only_first: int, only_second: int) -> float:
    """Return how likely such a lead is by chance, if both systems were equally good.

    Both systems worked on the same cases. So only the cases count that exactly one of them fixed.
    This is McNemar's exact test, with two sides.
    """
    different = only_first + only_second
    fewer = min(only_first, only_second)
    tail = sum(comb(different, wins) for wins in range(fewer + 1)) / 2**different
    return float(min(1.0, 2 * tail))
