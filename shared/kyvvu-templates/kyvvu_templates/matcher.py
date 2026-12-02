# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""First-match-wins rule evaluation.

Returns the first rule whose ``match`` conditions all pass. Rendering its
behavior is a separate phase after selection.
"""
from __future__ import annotations

from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.condition_evaluator import evaluate


def _select_rule(rules: list[dict[str, Any]], context: dict[str, Any]) -> dict[str, Any] | None:
    """Choose the first rule without rendering or copying its payload fields."""
    for rule in rules:
        limits.current().tick()
        if evaluate(context, rule.get("match", {})):
            return rule
    return None
