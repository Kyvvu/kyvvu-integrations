# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""CrewAI call hooks use a template-derived kind and export the resolved behavior."""

from __future__ import annotations

from typing import Any

from crewai.events import (  # type: ignore[import-untyped]
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
)

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter
from kyvvu_templates import BehaviorTemplate


def test_crewai_model_call_matches_kind_and_exports_resolved_step(event_bus: Any) -> None:
    template = BehaviorTemplate({
        "name": "crewai-kind-context",
        "format_version": 2,
        "context_keys": ["event", "kind"],
        "context": {"kind": {"$expr": "'step.model' if raw.get('event') == 'llm_call_started' else raw.get('kind')"}},
        "rules": [
            {
                "id": event,
                "match": {"event": event},
                "behavior": {
                    "kind": action_kind,
                    "step_name": event,
                    **({"verb": "GET" if event == "on_message_in" else "POST"}
                       if action_kind == "step.message" else {}),
                },
            }
            for event, action_kind in (
                ("crew_kickoff_started", "task.start"),
                ("crew_kickoff_completed", "task.end"),
                ("crew_kickoff_failed", "task.error"),
                ("on_message_in", "step.message"),
                ("on_message_out", "step.message"),
            )
        ] + [{
            "id": "model-by-kind",
            "match": {"event": "llm_call_started", "kind": "step.model"},
            "behavior": {"kind": "step.exec", "step_name": "matched-model-kind"},
        }],
    })
    client = Kyvvu(
        agent_id="crewai-kind-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    captured: list[dict[str, Any]] = []
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )
    KyvvuCrewAIListener(client, template=template)

    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    event_bus.emit(LLMCallStartedEvent(call_id="model-1", model="test-model"))
    event_bus.emit(LLMCallCompletedEvent(call_id="model-1", response="reply"))
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew", output="reply"))

    [step] = [step for step in captured if step["step_name"] == "matched-model-kind"]
    assert step["kind"] == "step.exec"
    assert "step_type" not in step
