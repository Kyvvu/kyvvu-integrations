"""Claude Code tool IDs survive hook history and history replay."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks


def _start_governed_session(
    config_dir: Path, session_id: str, *, policy_field: str = "step_name",
) -> None:
    config_mod.save(config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test",
        agent_id="agent-1",
        enforce=True,
        environment="development",
        risk_classification="limited",
    ), config_dir=config_dir)
    (config_dir / "policy_cache.json").write_text(json.dumps({
        "fetched_at": "2099-01-01T00:00:00Z",
        "etag": "",
        "api_url": "http://localhost:8000",
        "policies": [{
            "id": 1,
            "name": "required-field",
            "enforcement_point": "step_execution",
            "rule_type": "field_not_empty",
            "params": {"field": policy_field},
            "severity": "critical",
            "enabled": True,
        }],
    }))
    hooks.handle_session_start({
        "hook_event_name": "SessionStart",
        "session_id": session_id,
        "source": "startup",
    }, config_dir=config_dir)


def _tool_event(session_id: str, hook_name: str, tool_use_id: str) -> dict[str, Any]:
    return {
        "hook_event_name": hook_name,
        "session_id": session_id,
        "tool_use_id": tool_use_id,
        "tool_name": "Read",
        "tool_input": {"file_path": "/tmp/action-id-test.txt"},  # noqa: S108 - fixture input
        "tool_output": "contents",
    }


def test_pre_tool_use_sends_the_tool_id_as_the_open_intent_action_id(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "session-pre")
    evaluated_before = len(serve.evaluated)

    hooks.handle_pre_tool_use(
        _tool_event("session-pre", "PreToolUse", "tool-use-42"),
        config_dir=tmp_config_dir,
    )

    # The pre-tool intent was evaluated on the serve under Claude's tool id.
    assert len(serve.evaluated) == evaluated_before + 1
    assert serve.evaluated[-1]["action_id"] == "tool-use-42"


def test_post_tool_use_records_the_step_under_claudes_tool_use_id(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "session-post")

    hooks.handle_post_tool_use(
        _tool_event("session-post", "PostToolUse", "tool-use-43"),
        config_dir=tmp_config_dir,
    )

    recorded = [st for st in serve.recorded if st.get("action_id") == "tool-use-43"]
    assert len(recorded) == 1


def test_blocked_tool_keeps_its_tool_use_id_on_the_serve(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(
        tmp_config_dir, "session-blocked", policy_field="properties.agent.framework",
    )

    verdict = hooks.handle_pre_tool_use(
        _tool_event("session-blocked", "PreToolUse", "blocked-tool-42"),
        config_dir=tmp_config_dir,
    )

    assert verdict["hookSpecificOutput"]["permissionDecision"] == "deny"
    # The blocked intent was evaluated under Claude's tool id; the serve
    # refuses the settlement of a step that was never registered (the 422 the
    # hook treats as the best-effort settlement it is).
    assert serve.evaluated[-1]["action_id"] == "blocked-tool-42"
    # The blocked intent left no settled step (the session's task.start, which
    # SessionStart opens the task with, is not one).
    assert not [step for step in serve.recorded if step["kind"] != "task.start"]
