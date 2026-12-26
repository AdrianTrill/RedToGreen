"""Finds the assertions in a test that are really executed and can really fail."""

import ast
from collections.abc import Sequence

EXPECTED_ERRORS = {"raises", "warns", "deprecated_call"}
CATCHES_ASSERTIONS = {"AssertionError", "Exception", "BaseException"}


def effective_assertions(body: Sequence[ast.stmt]) -> int:
    """Count the assertions that matter.

    Leaves out those after a `return` or behind `if False`, those whose error is caught, and those
    that are always true, such as `assert x or True`.
    """
    count = 0
    for statement in body:
        count += _in_statement(statement)
        if isinstance(statement, ast.Return | ast.Raise | ast.Continue | ast.Break):
            break
    return count


def called_name(node: ast.expr) -> str:
    """Return "raises" for `pytest.raises(...)`, `raises(...)` or a bare `pytest.raises`."""
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ""


def _in_statement(statement: ast.stmt) -> int:
    match statement:
        case ast.Assert(test=test):
            return int(not _always_true(test))
        case ast.Expr(value=value) | ast.Assign(value=value):
            return int(_is_assertion_call(value))
        case ast.If(test=test, body=body, orelse=orelse):
            then = 0 if _always_false(test) else effective_assertions(body)
            return then + (0 if _always_true(test) else effective_assertions(orelse))
        case ast.For(body=body, orelse=orelse) | ast.AsyncFor(body=body, orelse=orelse):
            return effective_assertions(body) + effective_assertions(orelse)
        case ast.While(test=test, body=body, orelse=orelse):
            then = 0 if _always_false(test) else effective_assertions(body)
            return then + effective_assertions(orelse)
        case ast.With(items=items, body=body) | ast.AsyncWith(items=items, body=body):
            return _in_with([item.context_expr for item in items], body)
        case ast.Try() | ast.TryStar():
            return _in_try(statement)
        case ast.Match(cases=cases):
            return sum(effective_assertions(case.body) for case in cases)
        case ast.FunctionDef(body=body) | ast.AsyncFunctionDef(body=body):
            return effective_assertions(body)
    return 0


def _in_with(contexts: list[ast.expr], body: list[ast.stmt]) -> int:
    expected_errors = sum(
        called_name(context) in EXPECTED_ERRORS or _is_assertion_call(context)
        for context in contexts
    )
    swallowed = any(
        called_name(context) == "suppress"
        and isinstance(context, ast.Call)
        and _catches_assertions(context.args)
        for context in contexts
    )
    return expected_errors + (0 if swallowed else effective_assertions(body))


def _in_try(statement: ast.Try | ast.TryStar) -> int:
    swallowed = any(
        (handler.type is None or _catches_assertions([handler.type]))
        and not any(isinstance(node, ast.Raise) for node in ast.walk(handler))
        for handler in statement.handlers
    )
    return (
        (0 if swallowed else effective_assertions(statement.body))
        + sum(effective_assertions(handler.body) for handler in statement.handlers)
        + effective_assertions(statement.orelse)
        + effective_assertions(statement.finalbody)
    )


def _catches_assertions(errors: Sequence[ast.expr]) -> bool:
    names = {called_name(node) for error in errors for node in _members(error)}
    return bool(names & CATCHES_ASSERTIONS)


def _members(node: ast.expr) -> Sequence[ast.expr]:
    return node.elts if isinstance(node, ast.Tuple) else [node]


def _is_assertion_call(node: ast.expr) -> bool:
    if isinstance(node, ast.Await):
        node = node.value
    if not isinstance(node, ast.Call):
        return False
    is_assertion = called_name(node).startswith("assert") or called_name(node) == "fail"
    only_constants = bool(node.args) and all(isinstance(arg, ast.Constant) for arg in node.args)
    return is_assertion and (called_name(node) == "fail" or not only_constants)


def _always_true(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return bool(value)
        case ast.Tuple(elts=items) | ast.List(elts=items) | ast.Set(elts=items):
            return bool(items)
        case ast.Dict(keys=keys):
            return bool(keys)
        case ast.Lambda():
            return True
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _always_false(operand)
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_always_true(value) for value in values)
        case ast.BoolOp(op=ast.And(), values=values):
            return all(_always_true(value) for value in values)
        case ast.Compare(left=left, ops=[ast.Eq() | ast.Is() | ast.LtE() | ast.GtE()]):
            return ast.dump(left) == ast.dump(node.comparators[0])
    return False


def _always_false(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=value):
            return not value
        case ast.Name(id="TYPE_CHECKING"):
            return True
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _always_true(operand)
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_always_false(value) for value in values)
    return False
