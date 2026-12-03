# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""A template matches on and sets a behavior's kind, never the retired step_type."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from kyvvu_engine import ActionKind, Behavior

from kyvvu_templates import BehaviorTemplate, TemplateError


def _model_behavior(**changes: Any) -> Behavior:
    fields: dict[str, Any] = {
        "agent_id": "kind-agent",
        "task_id": "kind-task",
        "action_id": "kind-action",
        "timestamp": datetime(2026, 1, 1, tzinfo=UTC),
        "kind": ActionKind.step_model,
        "step_name": "generate",
        "output": {"status": "success"},
    }
    fields.update(changes)
    return Behavior.model_validate(fields)


def test_template_matches_on_kind_and_sets_behavior_kind(caplog: pytest.LogCaptureFixture) -> None:
    template = BehaviorTemplate({
        "name": "kind-template", "context_keys": ["kind"],
        "rules": [{
            "id": "model-call",
            "match": {"kind": "step.model"},
            "behavior": {"kind": "step.exec", "step_name": "run-generated-code"},
        }],
    })

    resolved = template.match({"kind": "step.model"})
    assert resolved == {
        "kind": "step.exec", "step_name": "run-generated-code",
    }
    assert _model_behavior(**resolved).kind == ActionKind.step_exec
    assert template.match({"kind": "step.exec"}) is None
    assert not [record for record in caplog.records if "kind" in record.getMessage()]


@pytest.mark.parametrize("section", ["match", "behavior"])
def test_template_rejects_step_type_with_kind_hint(section: str) -> None:
    rule = {
        "id": "model-call",
        "match": {"kind": "step.model"},
        "behavior": {"kind": "step.model"},
    }
    rule[section] = {"step_type": "step.model"}

    with pytest.raises(TemplateError, match=rf"(?s){section}.*step_type.*kind"):
        BehaviorTemplate({"name": "kind-template", "context_keys": ["kind"], "rules": [rule]})
