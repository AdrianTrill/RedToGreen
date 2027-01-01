"""Turns the results of a benchmark into tables."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import median

from redtogreen.benchmark.attempt import Attempt, System, is_fixed
from redtogreen.benchmark.stats import mcnemar, wilson_interval

NAMES = {
    System.REDTOGREEN: "RedToGreen",
    System.SMALL_MODEL: "RedToGreen, small model",
    System.ONE_PROMPT: "One prompt",
    System.FORMATTERS: "Formatters, no AI",
}

SECOND_TRY = "Fixed after a second try"

GAP = """\
Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good."""

Results = Mapping[System, Mapping[str, Attempt]]


def load_results(folder: Path) -> dict[System, dict[str, Attempt]]:
    """Read all results of one set of cases, by system and case."""
    results: dict[System, dict[str, Attempt]] = {}
    for system in System:
        attempts = [
            Attempt.model_validate_json(file.read_text())
            for file in sorted((folder / system).glob("*.json"))
        ]
        if attempts:
            results[system] = {attempt.case: attempt for attempt in attempts}
    return results


def write_tables(results: Results, groups: Mapping[str, Sequence[str]]) -> str:
    """Write one table per group of cases, then the comparison and the flagged runs.

    The first group has to hold all cases.
    """
    missing = [
        f"{system} {case}"
        for system, attempts in results.items()
        for cases in groups.values()
        for case in cases
        if case not in attempts
    ]
    if missing:
        raise ValueError(f"These cases have no result yet: {', '.join(dict.fromkeys(missing))}")
    parts = [_section(title, results, cases) for title, cases in groups.items()]
    everything = next(iter(groups.values()))
    parts += _comparisons_section(results, everything)
    parts += _own_patches(results[System.REDTOGREEN], everything)
    parts.append(_flagged(results, everything))
    return "\n\n".join(parts) + "\n"


def _section(title: str, results: Results, cases: Sequence[str]) -> str:
    return f"### {title} ({len(cases)})\n\n{_table(results, cases)}"


def _table(results: Results, cases: Sequence[str]) -> str:
    rows = [_row(system, results[system], cases) for system in System if system in results]
    if not any(len(known[case].tries) > 1 for known in results.values() for case in cases):
        for row in rows:
            del row[SECOND_TRY]
    return _markdown(rows)


def _markdown(rows: Sequence[Mapping[str, str]]) -> str:
    lines = [list(rows[0]), ["---"] * len(rows[0]), *(list(row.values()) for row in rows)]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _row(system: System, attempts: Mapping[str, Attempt], cases: Sequence[str]) -> dict[str, str]:
    known = [attempts[case] for case in cases]
    fixed = sum(attempt.fixed_at_once for attempt in known)
    low, high = wilson_interval(fixed, len(cases))
    later = sum(attempt.fixed for attempt in known)
    wrong = sum(attempt.wrong_fix for attempt in known)
    handed_in = sum(bool(attempt.tries) for attempt in known)
    minutes = median(attempt.spent.seconds for attempt in known) / 60 if known else 0
    cost = sum(attempt.spent.cost_usd for attempt in known) / max(1, len(known))
    second = f"{later} ({_percent(later, len(cases))})" if system is System.REDTOGREEN else "-"
    return {
        "System": NAMES[system],
        "Fixed": f"{fixed} ({_percent(fixed, len(cases))})",
        "95% interval": f"{low:.0%} to {high:.0%}",
        SECOND_TRY: second,
        "Right patches": f"{fixed} of {handed_in} ({_percent(fixed, handed_in)})",
        "Wrong fixes": str(wrong),
        "Median time": f"{minutes:.1f} min",
        "Cost each": f"${cost:.4f}",
    }


def _percent(count: int, total: int) -> str:
    return f"{count / total:.0%}" if total else "-"


def _comparisons_section(results: Results, cases: Sequence[str]) -> list[str]:
    rows = _comparisons(results, cases)
    return ["### Is the difference real?", _markdown(rows), GAP] if rows else []


def _own_patches(attempts: Mapping[str, Attempt], cases: Sequence[str]) -> list[str]:
    """Tell what the sandbox and the reviewer are worth. Older versions had no reviewer."""
    first = [attempts[case].tries[0] for case in cases if attempts[case].tries]
    if not any(attempt.review for attempt in first):
        return []
    kinds = {
        "Tested in the sandbox": [t for t in first if t.passes_sandbox],
        "Untested": [t for t in first if not t.passes_sandbox],
        "The reviewer would merge it": [t for t in first if t.review and t.review.can_be_merged],
        "The reviewer has doubts": [t for t in first if t.review and not t.review.can_be_merged],
        "The reviewer has no opinion": [t for t in first if not t.review],
    }
    rows: list[dict[str, str]] = []
    for name, tries in kinds.items():
        right = sum(is_fixed(attempt) for attempt in tries)
        share = f"{right} of {len(tries)} ({_percent(right, len(tries))})"
        rows.append({"RedToGreen's patches": name, "Right": share})
    return ["### What the sandbox and the reviewer are worth", _markdown(rows)]


def _comparisons(results: Results, cases: Sequence[str]) -> list[dict[str, str]]:
    fixed, wrong = _fixed_and_wrong(results[System.REDTOGREEN], cases)
    rows: list[dict[str, str]] = []
    for system in System:
        if system in results and system is not System.REDTOGREEN:
            their_fixed, their_wrong = _fixed_and_wrong(results[system], cases)
            rows += [
                _gap(f"{NAMES[system]}: fixed", fixed, their_fixed),
                _gap(f"{NAMES[system]}: wrong patch", wrong, their_wrong),
            ]
    return rows


def _fixed_and_wrong(
    attempts: Mapping[str, Attempt], cases: Sequence[str]
) -> tuple[set[str], set[str]]:
    handed_in = {case for case in cases if attempts[case].tries}
    fixed = {case for case in handed_in if attempts[case].fixed_at_once}
    return fixed, handed_in - fixed


def _gap(name: str, ours: set[str], theirs: set[str]) -> dict[str, str]:
    only_ours, only_theirs = len(ours - theirs), len(theirs - ours)
    chance = mcnemar(only_ours, only_theirs)
    return {
        "Compared with": name,
        "Only RedToGreen": str(only_ours),
        "Only the other": str(only_theirs),
        "By chance": "less than 0.1%" if chance < 0.001 else f"{chance:.1%}",
    }


def _flagged(results: Results, cases: Sequence[str]) -> str:
    """List the runs that had a later release within reach, and show how the others went."""
    flagged = {
        system: [case for case in cases if attempts[case].downloaded_itself]
        for system, attempts in results.items()
    }
    listed = [
        f"- {NAMES[system]}: {', '.join(found)}" for system, found in flagged.items() if found
    ]
    title = "### Runs that downloaded the project itself from PyPI"
    if not listed:
        return f"{title}\n\nNone."
    others = [case for case in cases if not any(case in found for found in flagged.values())]
    rest = _section("All cases without such a run", results, others)
    return "\n".join([title, "", *listed, "", rest])
