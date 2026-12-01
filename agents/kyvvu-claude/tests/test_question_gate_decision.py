"""Answered Claude questions are recorded without granting human approval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import kyvvu_engine

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks
from kyvvu_claude.mapper import map_tool_to_behavior
from kyvvu_engine.schemas import Action, ActionKind, EvalContext


def test_question_mapping_uses_human_kind_without_a_guard_group() -> None:
    question = {"question": "Approve the action?"}
    intended = map_tool_to_behavior("AskUserQuestion", question, "task", 1)
    completed = map_tool_to_behavior(
        "AskUserQuestion", question, "task", 1, tool_output="Approved"
    )
    assert intended.kind is ActionKind.step_gate
    assert intended.properties["kind"] == "human"
    assert "guard" not in intended.properties
    assert intended.output is None
    assert completed.properties["kind"] == "human"
    assert "guard" not in completed.properties
    assert completed.output is not None
    assert "decision" not in completed.output
    exported = kyvvu_engine.build_step_dicts([completed], redaction="sha256")[0]
    assert exported["properties"]["kind"] == "human"
    assert "guard" not in exported["properties"]
    assert "Approve the action?" not in str(exported)
    assert "decision" not in exported["output"]


def test_completed_question_recorded_on_the_serve_has_no_decision(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    config_mod.save(config_mod.Config(
        api_url="http://localhost:8000", api_key="KvKey-test",
        agent_id="agent-question", enforce=True, environment="development",
        risk_classification="limited", log_location="none", incident_location="none",
        flush_threshold=0,
    ), config_dir=tmp_config_dir)
    (tmp_config_dir / "policy_cache.json").write_text(json.dumps({
        "fetched_at": "2099-01-01T00:00:00Z",
        "etag": "",
        "api_url": "http://localhost:8000",
        "policies": [{
            "id": 1, "name": "steps need names", "enforcement_point": "step_execution",
            "rule_type": "field_not_empty", "params": {"field": "step_name"},
            "severity": "critical", "enabled": True,
        }],
    }), encoding="utf-8")

    def invoke(event: dict[str, Any]) -> dict[str, Any]:
        return hooks.handle_hook(
            json.dumps(event), config_dir=tmp_config_dir,
            log_file=tmp_config_dir / "hook.log",
        )

    session_id = "question-gate"
    invoke({"hook_event_name": "SessionStart", "session_id": session_id, "source": "startup"})
    event = {
        "session_id": session_id, "tool_use_id": "question-one",
        "tool_name": "AskUserQuestion", "tool_input": {"question": "Continue?"},
    }
    assert invoke({"hook_event_name": "PreToolUse", **event}) == {}
    assert invoke({
        "hook_event_name": "PostToolUse", **event, "tool_output": "Approved",
    }) == {}

    # The question remains in the audit trail without claiming approval.
    gates = [step for step in serve.recorded if step.get("kind") == "step.gate"]
    assert len(gates) == 1
    assert gates[0]["properties"]["kind"] == "human"
    assert "guard" not in gates[0]["properties"]
    assert "decision" not in gates[0]["output"]


@pytest.mark.parametrize("answer", ["Approved", "No", "Use requests"])
@pytest.mark.parametrize("gate_params", [{"gate_kind": "human"}, {}])
def test_answered_question_does_not_satisfy_gate_policy(
    answer: str, gate_params: dict[str, str],
) -> None:
    engine = kyvvu_engine.PolicyEngine()
    engine.load_policies([{
        "id": 1, "name": "disclosure required", "enforcement_point": "step_execution",
        "rule_type": "step_requires_gate",
        "params": {"target_kinds": ["step.message"], **gate_params},
        "severity": "critical", "enabled": True,
    }])
    engine.record(map_tool_to_behavior(
        "AskUserQuestion", {"question": "Which library?"}, "task", 1,
        tool_output=answer,
    ))
    message = map_tool_to_behavior("SendMessage", {"content": "Hello"}, "task", 2)
    assert engine.evaluate(message, EvalContext(agent_id="", task_id="task")).action is Action.block
