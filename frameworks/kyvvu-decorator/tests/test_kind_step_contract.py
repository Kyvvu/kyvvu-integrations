# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""decorator integration steps and bundled templates use kind as the behavior category."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter
from kyvvu_templates import BehaviorTemplate

from kyvvu import Kyvvu
from kyvvu.schemas import ActionKind


def _client_with_steps(
    template: BehaviorTemplate | None = None,
) -> tuple[Kyvvu, list[dict[str, Any]]]:
    captured: list[dict[str, Any]] = []
    options: dict[str, Any] = {"template": template} if template is not None else {}
    client = Kyvvu(
        agent_id="kind-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
        **options,
    )
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )
    return client, captured


def test_decorated_model_step_exports_kind_without_step_type() -> None:
    client, captured = _client_with_steps()
    client.start_task("decorated-kind-task")

    @client.step(kind=ActionKind.step_model, step_name="generate")
    def generate(prompt: str) -> str:
        return f"reply to {prompt}"

    assert generate("hello") == "reply to hello"
    client.end_task()

    [step] = [step for step in captured if step["step_name"] == "generate"]
    assert step["kind"] == "step.model"
    assert "step_type" not in step


def test_manual_model_step_exports_kind_without_step_type() -> None:
    client, captured = _client_with_steps()
    client.start_task("manual-kind-task")
    client.add_step(kind=ActionKind.step_model, step_name="manual-generate", output={"reply": "hello"})
    client.end_task()

    [step] = [step for step in captured if step["step_name"] == "manual-generate"]
    assert step["kind"] == "step.model"
    assert "step_type" not in step


def test_decorator_matches_kind_context_and_uses_template_kind() -> None:
    boundary_kinds = (
        ActionKind.task_start, ActionKind.task_end, ActionKind.task_error, ActionKind.task_idle,
    )
    template = BehaviorTemplate({
        "name": "kind-context",
        "rules": [
            *(
                {
                    "id": action_kind.value,
                    "match": {"kind": action_kind.value},
                    "behavior": {"kind": action_kind.value, "step_name": action_kind.value},
                }
                for action_kind in boundary_kinds
            ),
            {
                "id": "model-to-exec",
                "match": {"kind": "step.model"},
                "behavior": {"kind": "step.exec", "step_name": "resolved-by-kind-rule"},
            },
        ],
    })
    client, captured = _client_with_steps(template)
    client.start_task("template-kind-task")

    @client.step(kind=ActionKind.step_model)
    def generate() -> str:
        return "done"

    assert generate() == "done"
    client.end_task()

    [step] = [step for step in captured if step["step_name"] == "resolved-by-kind-rule"]
    assert step["kind"] == "step.exec"
    assert "step_type" not in step


@pytest.mark.parametrize("method", ["step", "add_step"])
def test_sdk_keyword_step_type_is_rejected_with_kind_hint(method: str) -> None:
    client, _ = _client_with_steps()
    client.start_task("legacy-key-task")

    with pytest.raises((TypeError, ValueError), match=r"(?s)step_type.*kind"):
        if method == "step":
            client.step(step_type=ActionKind.step_model)
        else:
            client.add_step(step_type=ActionKind.step_model, step_name="generate")


def test_bundled_templates_and_patterns_set_kind_without_step_type() -> None:
    template_dir = Path(__file__).resolve().parents[1] / "kyvvu" / "templates"
    paths = sorted(template_dir.rglob("*.yaml"))
    assert paths

    for path in paths:
        template = BehaviorTemplate.from_path(path)
        assert template.rules, path
        for rule in template.rules:
            assert "kind" in rule["behavior"], (path, rule["id"])
            assert "step_type" not in rule["behavior"], (path, rule["id"])
            assert "step_type" not in rule["match"], (path, rule["id"])
