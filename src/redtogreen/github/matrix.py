"""Works out the combinations of a job matrix, following GitHub's rules."""

from collections.abc import Mapping
from itertools import product
from typing import Any

Combination = dict[str, Any]


def combinations(matrix: object) -> list[Combination]:
    """List every combination. A matrix that is computed while CI runs can't be known here."""
    if not isinstance(matrix, Mapping):
        return [{}]
    axes = {
        name: values
        for name, values in matrix.items()
        if name not in ("include", "exclude") and isinstance(values, list)
    }
    excluded, included = _entries(matrix, "exclude"), _entries(matrix, "include")
    result = [dict(zip(axes, values, strict=True)) for values in product(*axes.values())]
    if not axes:
        result = []
    result = [
        item for item in result if not any(entry.items() <= item.items() for entry in excluded)
    ]
    originals = [dict(item) for item in result]
    for entry in included:
        extends = [
            item
            for item, original in zip(result, originals, strict=False)
            if all(original[name] == entry[name] for name in original.keys() & entry.keys())
        ]
        for item in extends:
            item.update(entry)
        if not extends:
            result.append(dict(entry))
    no_matrix: Combination = {}
    return result or [no_matrix]


def _entries(matrix: Mapping[str, Any], name: str) -> list[Combination]:
    entries = matrix.get(name)
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]
