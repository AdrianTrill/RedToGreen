"""Evaluates GitHub Actions expressions, such as `${{ matrix.python }}` or `runner.os == 'Linux'`.

Covers what appears in ordinary workflows. Values that only exist on GitHub, such as secrets or
the output of an action, are empty.
"""

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
VARIABLE = re.compile(r"\$\{\{\s*env\.(\w+)\s*\}\}")
TOKEN = re.compile(
    r"\s*(?:(?P<text>'(?:[^']|'')*')|(?P<number>-?\d+(?:\.\d+)?)"
    r"|(?P<operator>\|\||&&|[=!<>]=|[!<>()\[\],])|(?P<name>[A-Za-z_][\w.*-]*))"
)

Value = Any
Context = Mapping[str, Value]


def fill_in(text: str, context: Context) -> str:
    """Replace every `${{ ... }}` in a text by its value."""
    return EXPRESSION.sub(lambda match: _as_text(evaluate(match[1], context)), text)


def fill_in_script(text: str, context: Context) -> str:
    """Fill in a script. Variables that only an earlier step sets are left to the shell."""
    known = context.get("env", {})
    return fill_in(
        VARIABLE.sub(lambda found: found[0] if found[1] in known else f"${{{found[1]}}}", text),
        context,
    )


def could_be(printed: str, script: str) -> bool:
    """Tell whether a script can look like this once CI has filled in its values."""
    first, *others = (part for part in EXPRESSION.split(script.strip())[::2])
    if not others or not printed.startswith(first):
        return False
    *middle, last = others
    position = len(first)
    for part in middle:
        found = printed.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return printed.endswith(last) and len(printed) - len(last) >= position


def is_true(condition: str | bool, context: Context) -> bool:
    """Decide an `if:`, which may be written with or without `${{ }}`."""
    if isinstance(condition, bool):
        return condition
    whole = EXPRESSION.fullmatch(condition.strip())
    return _truthy(evaluate(whole[1] if whole else condition, context))


def evaluate(expression: str, context: Context) -> Value:
    """Return the value of an expression, or None if it uses something unknown."""
    try:
        return _Parser(expression, context).parse()
    except (IndexError, TypeError, ValueError):
        return None


class _Parser:
    def __init__(self, expression: str, context: Context) -> None:
        self._context = context
        self._tokens: list[tuple[str, str]] = []
        position, expression = 0, expression.strip()
        while position < len(expression):
            match = TOKEN.match(expression, position)
            if match is None:
                raise ValueError(expression)
            self._tokens.append((str(match.lastgroup), str(match[match.lastgroup or 0])))
            position = match.end()

    def parse(self) -> Value:
        value = self._either()
        if self._tokens:
            raise ValueError(self._tokens)
        return value

    def _next_is(self, *operators: str) -> bool:
        return bool(self._tokens) and self._tokens[0] in {("operator", text) for text in operators}

    def _take(self) -> str:
        return self._tokens.pop(0)[1]

    def _expect(self, operator: str) -> None:
        if self._take() != operator:
            raise ValueError(operator)

    def _either(self) -> Value:
        """`a || b` is the first true value, so it also works as a fallback."""
        value = self._both()
        while self._next_is("||"):
            self._take()
            other = self._both()
            value = value if _truthy(value) else other
        return value

    def _both(self) -> Value:
        value = self._comparison()
        while self._next_is("&&"):
            self._take()
            other = self._comparison()
            value = other if _truthy(value) else value
        return value

    def _comparison(self) -> Value:
        left = self._negation()
        if not self._next_is("==", "!=", "<", "<=", ">", ">="):
            return left
        return _compare(self._take(), left, self._negation())

    def _negation(self) -> Value:
        if self._next_is("!"):
            self._take()
            return not _truthy(self._negation())
        return self._value()

    def _value(self) -> Value:
        if self._next_is("("):
            self._take()
            value = self._either()
            self._expect(")")
            return value
        kind, text = self._tokens.pop(0)
        if kind == "text":
            return text[1:-1].replace("''", "'")
        if kind == "number":
            return float(text)
        if kind != "name":
            raise ValueError(text)
        if text in {"true", "false", "null"}:
            return {"true": True, "false": False, "null": None}[text]
        is_call = self._next_is("(")
        value = self._call(text) if is_call else _look_up(self._context, text.split("."))
        while self._next_is("["):
            self._take()
            value = _look_up(value, [_as_text(self._either())])
            self._expect("]")
        return value

    def _call(self, name: str) -> Value:
        self._expect("(")
        arguments: list[Value] = []
        while not self._next_is(")"):
            arguments.append(self._either())
            if self._next_is(","):
                self._take()
        self._expect(")")
        function = FUNCTIONS.get(name.lower())
        return function(*arguments) if function else None


def _look_up(value: Value, path: list[str]) -> Value:
    for key in path:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _truthy(value: Value) -> bool:
    return value not in (None, False, 0, "")


def _as_text(value: Value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return json.dumps(value) if isinstance(value, list | dict) else str(value)


def _compare(operator: str, left: Value, right: Value) -> bool:
    """Compare as GitHub does: texts without regard to case, everything else as numbers."""
    if isinstance(left, str) and isinstance(right, str):
        left, right = left.lower(), right.lower()
    elif type(left) is not type(right):
        left, right = _as_number(left), _as_number(right)
    match operator:
        case "==":
            return bool(left == right)
        case "!=":
            return bool(left != right)
        case "<":
            return bool(left < right)
        case "<=":
            return bool(left <= right)
        case ">":
            return bool(left > right)
    return bool(left >= right)


def _as_number(value: Value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return float("nan")


def _contains(where: Value, what: Value) -> bool:
    if isinstance(where, list):
        return any(_compare("==", item, what) for item in where)
    return _as_text(what).lower() in _as_text(where).lower()


FUNCTIONS: Mapping[str, Callable[..., Value]] = {
    "always": lambda: True,
    "success": lambda: True,
    "failure": lambda: False,
    "cancelled": lambda: False,
    "contains": _contains,
    "startswith": lambda text, start: _as_text(text).lower().startswith(_as_text(start).lower()),
    "endswith": lambda text, end: _as_text(text).lower().endswith(_as_text(end).lower()),
    "format": lambda text, *values: re.sub(
        r"\{(\d+)\}", lambda m: _as_text(values[int(m[1])]), text
    ),
    "fromjson": json.loads,
    "tojson": json.dumps,
}
