# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""First-match-wins rule evaluation.

Iterates a list of template rules in order and returns the (interpolated)
behavior dict from the first rule whose ``match`` conditions all pass.
"""
from __future__ import annotations

from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.condition_evaluator import evaluate
from kyvvu_templates.helpers import interpolate_dict


def _first_match(
    rules: list[dict[str, Any]],
    context: dict[str, Any],
    *, typed_expressions: bool = False, rule_formats: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """Return the interpolated behavior dict from the first matching rule.

    Rules are evaluated in list order; evaluation stops at the first match
    (first-match-wins).

    Args:
        rules: Ordered list of rule dicts, each with optional ``match`` and
            required ``behavior`` keys.
        context: Event or call context used for condition evaluation and
            string interpolation.

    Returns:
        Interpolated behavior field dict, or ``None`` when no rule matches.
    """
    for rule in rules:
        limits.current().tick()
        conditions = rule.get("match", {})
        if evaluate(context, conditions):
            behavior = rule.get("behavior", {})
            typed = rule_formats.get(rule["id"], 1) == 2 if rule_formats is not None else typed_expressions
            return interpolate_dict(behavior, context, typed_expressions=typed)
    return None
