# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Condition evaluator for template rule matching.

Evaluates a conditions dict against an event context.  All keys in the
conditions dict must match (implicit AND).  Returns ``True`` when every
condition passes.

Supported condition keys
------------------------
``<field>``
    Exact equality check.  ``field`` may be a dot-path (e.g. ``"serialized.name"``).
    ``{"event": "on_llm_start"}`` → ``context["event"] == "on_llm_start"``.

``name_pattern``
    Case-insensitive regex search against ``context["name"]``, the one name key
    on every surface (the decorator's function name, a callback's tool, model
    or chain name).  ``{"name_pattern": "^search.*"}`` →
    ``re.search(r"^search.*", name, re.I)``.  The pattern may match anywhere in
    the name; anchor with ``^`` and ``$`` when you mean the whole name.  A context with no ``name`` never
    matches, whatever the pattern (``.*`` included).
"""

from __future__ import annotations

import re
from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.bounded_regex import compile_pattern
from kyvvu_templates.helpers import _dotget

# Match keys whose value is a regex, mapped to the context key they test.
# ``schema.py`` compiles these at load, so a bad pattern fails there instead of
# silently never matching (the ``re.error`` guard below stays as a last resort
# for callers that hand ``evaluate`` conditions that never went through a
# template).
PATTERN_KEYS: dict[str, str] = {
    "name_pattern": "name",
}


def evaluate(context: dict[str, Any], conditions: dict[str, Any]) -> bool:
    """Return ``True`` if every condition in *conditions* passes.

    Args:
        context: Event or call context (arbitrary key/value dict).
        conditions: Map of condition key → expected value.

    Returns:
        ``True`` when all conditions match; ``False`` otherwise.
    """
    for key, expected in conditions.items():
        if not _check_one(context, key, expected):
            return False
    return True


def _check_one(context: dict[str, Any], key: str, expected: Any) -> bool:
    if key in PATTERN_KEYS:
        value = _dotget(context, PATTERN_KEYS[key])
        if value is None:
            # A missing key never matches; ``.*`` must not turn an absent
            # name into a catch-all.
            return False
        return _regex_match(expected, str(value))
    actual = _dotget(context, key)
    return bool(actual == expected)


def _regex_match(pattern: str, value: str) -> bool:
    try:
        return bool(compile_pattern(pattern, re.IGNORECASE).search(value, timeout=limits.REGEX_TIMEOUT))
    except re.error:
        return False
