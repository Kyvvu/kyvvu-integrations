# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Claude tool events map to Behaviors classified by kind."""

from __future__ import annotations

import json
from pathlib import Path

from kyvvu_engine.schemas import ActionKind
from kyvvu_templates import BehaviorTemplate

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks, mapper
from kyvvu_claude import session as session_mod


def test_bash_pre_tool_event_maps_to_step_exec_kind() -> None:
    behavior = mapper.map_tool_to_behavior(
        "Bash", {"command": "echo hello"}, "claude-task", 1, agent_id="claude-agent",
    )

    assert behavior.kind == ActionKind.step_exec
    assert behavior.verb is None
    assert behavior.properties["command"] == "echo hello"
    serialized = behavior.model_dump(mode="json")
    assert serialized["kind"] == "step.exec"
    assert "step_type" not in serialized


def test_bash_pre_tool_hook_evaluates_and_caches_a_kind_behavior(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    config_mod.save(config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test",
        agent_id="claude-kind-agent",
        enforce=True,
        environment="development",
        risk_classification="limited",
        log_location="none",
        incident_location="none",
    ), config_dir=tmp_config_dir)
    (tmp_config_dir / "policy_cache.json").write_text(json.dumps({
        "fetched_at": "2099-01-01T00:00:00Z",
        "etag": "",
        "api_url": "http://localhost:8000",
        "policies": [{
            "id": 1,
            "name": "bash-kind",
            "enforcement_point": "step_execution",
            "rule_type": "field_in_list",
            "params": {"field": "kind", "values": ["step.exec"]},
            "severity": "critical",
            "enabled": True,
        }],
    }), encoding="utf-8")
    session_mod.create_session("bash-kind-session", config_dir=tmp_config_dir)

    result = hooks.handle_hook(json.dumps({
        "hook_event_name": "PreToolUse",
        "session_id": "bash-kind-session",
        "tool_use_id": "bash-kind-tool",
        "tool_name": "Bash",
        "tool_input": {"command": "echo hello"},
    }), config_dir=tmp_config_dir, log_file=tmp_config_dir / "hook.log")

    assert result == {}
    # The serve evaluated the intent as an exec kind, with no legacy step_type.
    assert len(serve.evaluated) == 1
    evaluated = serve.evaluated[0]
    assert evaluated["kind"] == ActionKind.step_exec.value
    assert "step_type" not in evaluated


def test_claude_template_rules_set_kind_without_step_type() -> None:
    template_path = Path(mapper.__file__).parent / "templates" / "claude-code.template.yaml"
    template = BehaviorTemplate.from_path(template_path)

    assert template.rules
    for rule in template.rules:
        assert "kind" in rule["behavior"], rule["id"]
        assert "step_type" not in rule["behavior"], rule["id"]
        assert "step_type" not in rule["match"], rule["id"]
