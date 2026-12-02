"""Data-only expressions for format 2 templates; never eval or execute Python.

The AST is interpreted with an explicit operation and callable allowlist. Values
are JSON-like data. No attributes, imports, mutation or arbitrary calls escape
this interpreter. Captured strings are never parsed as expressions.
"""
from __future__ import annotations

import ast
import operator
import re
import shlex
from collections.abc import Callable, Iterator
from functools import lru_cache
from inspect import signature
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlparse

from kyvvu_templates import limits
from kyvvu_templates.bounded_regex import compile_pattern
from kyvvu_templates.schema import TemplateError


def _search(pattern: str, text: str, group: int | str = 0, flags: int = 0) -> str:
    match = compile_pattern(pattern, flags).search(text)
    return (match.group(group) or "") if match else ""


def _split(pattern: str, text: str, maxsplit: int = 0, flags: int = 0) -> list[Any]:
    if maxsplit < 0:
        return [text]
    result: list[Any] = []
    start = 0
    size = 0
    for match in compile_pattern(pattern, flags).finditer(text):
        limits.current().tick(iteration=True)
        parts = [text[start:match.start()], *match.groups()]
        size += sum(len(part) + 1 if isinstance(part, str) else 1 for part in parts)
        limits.current().check_allocation(size)
        result.extend(parts)
        start = match.end()
        if maxsplit and len(result) // (1 + len(match.groups())) >= maxsplit:
            break
    result.append(text[start:])
    return result


def _sub(pattern: str, replacement: str, text: str, count: int = 0, flags: int = 0) -> str:
    # Backreferences may copy the whole input at every matching position.
    expansion = len(replacement) * (len(text) if "\\" in replacement else 1)
    limits.current().check_allocation(len(text) + (len(text) + 1) * expansion)
    return compile_pattern(pattern, flags).sub(replacement, text, count)


def _host(value: str) -> str:
    if "://" not in value:
        return ""
    try:
        return urlparse(value).hostname or ""
    except ValueError:
        return ""


def _words(value: str) -> list[str]:
    try:
        return shlex.split(value)
    except ValueError:
        return []


def _loopback(value: str) -> bool:
    try:
        return ip_address(value).is_loopback
    except ValueError:
        return False


def truncate(value: Any, max_length: int = 2000) -> Any:
    """Return a bounded string with its original length; keep nonstrings."""
    if isinstance(value, str) and len(value) > max_length:
        return value[:max_length] + f"... [truncated, {len(value)} chars total]"
    return value


def truncate_dict(value: dict[str, Any], max_length: int = 2000) -> dict[str, Any]:
    """Bound string leaves in mappings, preserving the captured structure."""
    return {k: truncate_dict(v, max_length) if isinstance(v, dict) else truncate(v, max_length)
            for k, v in value.items()}


_REGEX_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "search": _search, "fullmatch": lambda p, s: bool(compile_pattern(p).fullmatch(s)),
    "split": _split, "sub": _sub,
}
_REGEX_SIGNATURES = {name: signature(function) for name, function in _REGEX_FUNCTIONS.items()}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "str": str, "int": int, "bool": bool, "dict": dict, "list": list,
    "len": len, "min": min, "max": max, "sorted": sorted, "set": set,
    "any": any, "all": all, "isinstance": isinstance, "enumerate": enumerate,
    "first": lambda values, default=None: next(iter(values), default),
    **_REGEX_FUNCTIONS, "host": _host, "shell_words": _words,
    "loopback": _loopback, "truncate": truncate,
}
_METHODS: dict[type[Any], frozenset[str]] = {
    dict: frozenset({"get", "keys", "values", "items"}),
    str: frozenset({"lower", "upper", "strip", "rstrip", "split", "rsplit", "rpartition",
                    "startswith", "endswith", "removeprefix", "removesuffix", "join", "replace"}),
}
_TYPES = {"str": str, "int": int, "bool": bool, "dict": dict, "list": list}
_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {ast.Add: operator.add}
_COMPARE: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not,
}
_NODES = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Store, ast.Dict, ast.List,
          ast.Tuple, ast.Set, ast.Subscript, ast.Slice, ast.IfExp, ast.BoolOp, ast.And, ast.Or,
          ast.UnaryOp, ast.Not, ast.USub, ast.BinOp, ast.Add, ast.Compare, *_COMPARE,
          ast.Call, ast.keyword, ast.Attribute, ast.ListComp, ast.DictComp, ast.comprehension)


def _validate_regex_call(node: ast.Call) -> None:
    if not isinstance(node.func, ast.Name) or node.func.id not in _REGEX_SIGNATURES:
        return
    parameters = _REGEX_SIGNATURES[node.func.id]
    try:
        bound = parameters.bind_partial(*node.args, **{kw.arg: kw.value for kw in node.keywords if kw.arg is not None})
    except TypeError:
        return  # Invalid argument bindings are reported by the runtime callable.
    pattern = bound.arguments.get(next(iter(parameters.parameters)))
    flags_node = bound.arguments.get('flags', ast.Constant(value=0))
    try:
        flags = ast.literal_eval(flags_node)
    except (ValueError, TypeError):
        return  # Context-dependent flags must be validated with their runtime value.
    if not isinstance(flags, int):
        return
    if isinstance(pattern, ast.Constant) and isinstance(pattern.value, str):
        try:
            compile_pattern(pattern.value, flags)
        except (re.error, limits.BudgetError) as exc:
            raise TemplateError(f'Invalid expression regex: {exc}') from exc


@lru_cache(maxsize=2048)
def parse(expression: str) -> ast.expr:
    """Validate the entire expression before any event can reach it."""
    if len(expression) > limits.MAX_EXPRESSION:
        raise TemplateError("Expression input budget exceeded")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise TemplateError(f"Invalid template expression: {expression!r}") from exc
    pending: list[tuple[ast.AST, int]] = [(tree, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > limits.MAX_AST_NODES or depth > limits.MAX_AST_DEPTH:
            raise TemplateError("Expression AST budget exceeded")
        pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        if not isinstance(node, _NODES):
            raise TemplateError(f"Unsupported template expression operation: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise TemplateError("Private names are not template expressions")
        if isinstance(node, ast.Attribute) and node.attr not in set().union(*_METHODS.values()):
            raise TemplateError(f"Unsupported expression method: {node.attr}")
        if isinstance(node, ast.keyword) and node.arg is None:
            raise TemplateError("Use dictionary unpacking inside a literal, not keyword unpacking")
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS:
                _validate_regex_call(node)
                continue
            if isinstance(node.func, ast.Attribute):
                continue
            raise TemplateError("Only named template functions and data methods may be called")
    return tree.body


def validate(value: Any) -> None:
    """Validate expression nodes recursively at template load time."""
    if isinstance(value, dict):
        if "$expr" in value:
            if set(value) != {"$expr"} or not isinstance(value["$expr"], str):
                raise TemplateError("An expression must be exactly {'$expr': 'expression'}")
            parse(value["$expr"])
        else:
            for item in value.values():
                validate(item)
    elif isinstance(value, list):
        for item in value:
            validate(item)


def render(value: Any, scope: dict[str, Any]) -> Any:
    """Resolve expression nodes; never reinterpret an expression's result."""
    if isinstance(value, dict):
        if "$expr" in value:
            return _evaluate(parse(value["$expr"]), scope)
        return {key: render(item, scope) for key, item in value.items()}
    if isinstance(value, list):
        return [render(item, scope) for item in value]
    return value


def _bind(target: ast.expr, value: Any, scope: dict[str, Any]) -> None:
    if isinstance(target, ast.Name):
        scope[target.id] = value
    elif isinstance(target, (ast.Tuple, ast.List)):
        for item, part in zip(target.elts, value, strict=True):
            _bind(item, part, scope)
    else:
        raise TemplateError("Comprehension targets must be names")


def _scopes(
    generators: list[ast.comprehension], scope: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    if not generators:
        yield scope
        return
    head, *tail = generators
    for value in _evaluate(head.iter, scope):
        limits.current().tick(iteration=True)
        limits.current().allocate(len(scope))
        child = dict(scope)
        _bind(head.target, value, child)
        if all(_evaluate(condition, child) for condition in head.ifs):
            yield from _scopes(tail, child)


def _evaluate(node: ast.expr, scope: dict[str, Any]) -> Any:
    limits.current().tick()
    handler = _HANDLERS.get(type(node))
    if handler is None:
        raise TemplateError(f"Unsupported expression: {type(node).__name__}")
    return limits.current().result(handler(node, scope))


def _sequence(node: ast.List | ast.Tuple | ast.Set, scope: dict[str, Any]) -> Any:
    values = [_evaluate(item, scope) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(values)
    return set(values) if isinstance(node, ast.Set) else values


def _dictionary(node: ast.Dict, scope: dict[str, Any]) -> dict[Any, Any]:
    result = {}
    for key, value in zip(node.keys, node.values, strict=True):
        if key is None:
            result.update(_evaluate(value, scope))
        else:
            result[_evaluate(key, scope)] = _evaluate(value, scope)
    return result


def _boolean(node: ast.BoolOp, scope: dict[str, Any]) -> Any:
    result = _evaluate(node.values[0], scope)
    for item in node.values[1:]:
        if (isinstance(node.op, ast.And) and not result) or (isinstance(node.op, ast.Or) and result):
            break
        result = _evaluate(item, scope)
    return result


def _comparison(node: ast.Compare, scope: dict[str, Any]) -> bool:
    left = _evaluate(node.left, scope)
    for operation, right_node in zip(node.ops, node.comparators, strict=True):
        right = _evaluate(right_node, scope)
        if not _COMPARE[type(operation)](left, right):
            return False
        left = right
    return True


def _bounded_values(value: Any) -> list[Any]:
    result = []
    for item in value:
        limits.current().tick(iteration=True)
        result.append(item)
    limits.current().result(result)
    return result


def _call(node: ast.Call, scope: dict[str, Any]) -> Any:
    function: Callable[..., Any]
    if isinstance(node.func, ast.Name):
        function = _FUNCTIONS[node.func.id]
    elif isinstance(node.func, ast.Attribute):
        receiver = _evaluate(node.func.value, scope)
        if node.func.attr not in _METHODS.get(type(receiver), frozenset()):
            raise TemplateError(f"Method {node.func.attr} is not available on {type(receiver).__name__}")
        function = getattr(receiver, node.func.attr)
    else:
        raise TemplateError("Unsupported callable")
    args = [_evaluate(arg, scope) for arg in node.args]
    kwargs = {kw.arg: _evaluate(kw.value, scope) for kw in node.keywords if kw.arg is not None}
    if isinstance(node.func, ast.Name) and node.func.id in {"list", "dict", "set", "sorted", "min", "max", "any", "all"} and len(args) == 1:
        values = _bounded_values(args[0])
        if node.func.id == "sorted":
            # Comparison sorting can inspect every string at each merge level.
            budget = limits.current()
            budget.allocate(limits.data_size(values, budget.allocation_limit) * len(values).bit_length())
        if node.func.id != "dict" or not isinstance(args[0], dict):
            args[0] = values
    if isinstance(node.func, ast.Attribute) and isinstance(receiver, str):
        if node.func.attr == "replace":
            old = args[0] if args else kwargs.get("old", "")
            new = args[1] if len(args) > 1 else kwargs.get("new", "")
            limits.current().check_allocation(len(receiver) + (len(receiver) // max(1, len(old)) + 1) * len(new))
        elif node.func.attr == "join" and args:
            values = _bounded_values(args[0])
            limits.current().check_allocation(sum(len(value) for value in values) + len(receiver) * len(values))
            args[0] = values
    return function(*args, **kwargs)


# Dispatch by AST type, never by attributes or callables obtained from input.
_HANDLERS: dict[type[ast.AST], Callable[..., Any]] = {
    ast.Constant: lambda node, scope: node.value,
    ast.Name: lambda node, scope: _TYPES[node.id] if node.id in _TYPES else scope[node.id],
    ast.List: _sequence,
    ast.Tuple: _sequence,
    ast.Set: _sequence,
    ast.Dict: _dictionary,
    ast.Subscript: lambda node, scope: _evaluate(node.value, scope)[_evaluate(node.slice, scope)],
    ast.Slice: lambda node, scope: slice(*[
        _evaluate(item, scope) if item else None for item in (node.lower, node.upper, node.step)
    ]),
    ast.IfExp: lambda node, scope: _evaluate(node.body if _evaluate(node.test, scope) else node.orelse, scope),
    ast.BoolOp: _boolean,
    ast.UnaryOp: lambda node, scope: (
        not _evaluate(node.operand, scope) if isinstance(node.op, ast.Not) else -_evaluate(node.operand, scope)
    ),
    ast.BinOp: lambda node, scope: _BINARY[type(node.op)](_evaluate(node.left, scope), _evaluate(node.right, scope)),
    ast.Compare: _comparison,
    ast.Call: _call,
    ast.ListComp: lambda node, scope: [_evaluate(node.elt, child) for child in _scopes(node.generators, scope)],
    ast.DictComp: lambda node, scope: {
        _evaluate(node.key, child): _evaluate(node.value, child) for child in _scopes(node.generators, scope)
    },
}
