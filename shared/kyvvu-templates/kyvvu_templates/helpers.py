# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""String interpolation for template behavior fields.

Supports two expression forms inside ``{{ }}`` delimiters:

``{{ path }}``
    Dot-path lookup in the context dict.  Produces ``""`` when missing.

``{{ path | default('fallback') }}``
    Same lookup, produces *fallback* when the value is ``None`` or absent.
    Single- and double-quoted fallback strings are both accepted.

``{{ path | omit_empty }}``
    Same lookup, but when used as the whole value of a key in
    :func:`interpolate_dict` and the lookup yields nothing (``None`` or
    ``""``), the key is **omitted** from the result instead of being emitted
    as ``""``. That keeps "absent" distinguishable from "empty" downstream.

Implementation
--------------
One compiled regex finds ``{{ ... }}`` spans; the expression inside is
parsed with plain string operations — no nested regex, no two-pass scan.
"""

from __future__ import annotations

from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.bounded_regex import compile_pattern

# Compile at use time so importing the package needs no private regex API.
# Non-greedy matching keeps adjacent {{ ... }} blocks separate.
_EXPR = r"\{\{(.+?)\}\}"

_DEFAULT_SEP = " | default("
_OMIT_SUFFIX = "| omit_empty"


def interpolate(template_str: str, context: dict[str, Any]) -> str:
    """Replace ``{{ expr }}`` placeholders with values from *context*.

    Args:
        template_str: String possibly containing ``{{ }}`` expressions.
        context: Lookup dict; nested dicts are traversed via dot-paths.

    Returns:
        Fully interpolated string.
    """
    with limits.event_budget(context=context):
        return str(limits.current().result(_interpolate(template_str, context)))


def _interpolate(template_str: str, context: dict[str, Any]) -> str:
    limits.current().result(template_str)
    if "{{" not in template_str:
        limits.current().check_allocation(len(template_str))
        return template_str
    parts: list[str] = []
    start = size = 0
    for match in compile_pattern(_EXPR).finditer(template_str):
        literal = template_str[start:match.start()]
        replacement = _resolve((match.group(1) or "").strip(), context)
        size += len(literal) + len(replacement)
        limits.current().allocate(len(literal) + len(replacement))
        parts.extend((literal, replacement))
        start = match.end()
    limits.current().check_allocation(size + len(template_str) - start)
    parts.append(template_str[start:])
    return "".join(parts)


def interpolate_dict(
    d: dict[str, Any], context: dict[str, Any], *, typed_expressions: bool = False,
) -> dict[str, Any]:
    """Recursively interpolate all string leaves in *d*.

    Format 2 also traverses lists and resolves typed expressions; format 1
    preserves lists unchanged. Other non-string leaves pass through. A string
    that is exactly one ``{{ path | omit_empty }}`` expression resolving to
    nothing is dropped from the output, so the key is absent rather than empty.

    Args:
        d: Dict to interpolate (typically a ``behavior`` block from a rule).
        context: Lookup context.

    Returns:
        New dict with all string values interpolated.
    """
    with limits.event_budget(context=context):
        return _interpolate_dict(d, context, typed_expressions=typed_expressions)


def _interpolate_dict(
    d: dict[str, Any], context: dict[str, Any], *, typed_expressions: bool,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if typed_expressions and isinstance(v, dict) and "$expr" in v:
            from kyvvu_templates.expressions import render

            out[k] = render(v, context)
        elif typed_expressions and isinstance(v, list):
            out[k] = [_interpolate_item(item, context) for item in v]
        elif isinstance(v, str):
            rendered = interpolate(v, context)
            if rendered == "" and _is_omit_empty(v):
                continue
            out[k] = rendered
        elif isinstance(v, dict):
            out[k] = interpolate_dict(v, context, typed_expressions=typed_expressions)
        else:
            out[k] = v
    return out


def _interpolate_item(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if "$expr" in value:
            from kyvvu_templates.expressions import render

            return render(value, context)
        return interpolate_dict(value, context, typed_expressions=True)
    if isinstance(value, list):
        return [_interpolate_item(item, context) for item in value]
    return interpolate(value, context) if isinstance(value, str) else value


def _is_omit_empty(value: str) -> bool:
    """True when *value* is exactly one ``{{ path | omit_empty }}`` expression."""
    m = compile_pattern(_EXPR).fullmatch(value.strip())
    return m is not None and (m.group(1) or "").strip().endswith(_OMIT_SUFFIX)


def _resolve(expr: str, context: dict[str, Any]) -> str:
    """Resolve a single expression to a string value.

    Handles ``path`` and ``path | default('fallback')``.
    """
    fallback = ""
    if expr.endswith(_OMIT_SUFFIX):
        expr = expr[: -len(_OMIT_SUFFIX)].strip()
    if _DEFAULT_SEP in expr:
        path, rest = expr.split(_DEFAULT_SEP, 1)
        # rest: "'value')" or '"value")'
        fallback = rest.rstrip(")").strip("'\"")
        expr = path.strip()

    val = _dotget(context, expr)
    return limits.stringify(val) if val is not None else fallback


def _dotget(context: dict[str, Any], dotpath: str) -> Any:
    """Traverse *context* using dot-separated *dotpath*."""
    obj: Any = context
    for part in dotpath.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(part)
    return obj
