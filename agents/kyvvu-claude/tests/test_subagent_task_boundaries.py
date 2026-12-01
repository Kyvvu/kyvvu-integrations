"""Sub-agent activity shares the enclosing task's policy history."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kyvvu_claude import config, session_handlers as hooks


MAIN = "/home/u/.claude/projects/proj/session/main.jsonl"
CHILD = "/home/u/.claude/projects/proj/session/subagents/agent-aaa.jsonl"
SESSION_ID = "subagent-boundaries"


def _start_session(config_dir: Path, policies: list[dict[str, Any]]) -> None:
    config.save(
        config.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-123",
            agent_id="agent-test-id",
            agent_key="claude-code-test",
            log_location="none",
            incident_location="none",
            enforce=True,
        ),
        config_dir=config_dir,
    )
    (config_dir / "policy_cache.json").write_text(
        json.dumps({
            "fetched_at": "2099-01-01T00:00:00Z",
            "etag": "",
            "api_url": "http://localhost:8000",
            "policies": policies,
        }),
        encoding="utf-8",
    )
    hooks.handle_session_start(
        {"hook_event_name": "SessionStart", "session_id": SESSION_ID, "source": "startup"},
        config_dir=config_dir,
    )


def _post(config_dir: Path, tool: str, tool_input: dict[str, Any], path: str) -> None:
    hooks.handle_post_tool_use(
        {
            "hook_event_name": "PostToolUse",
            "session_id": SESSION_ID,
            "tool_name": tool,
            "tool_input": tool_input,
            "tool_output": "ok",
            "transcript_path": path,
        },
        config_dir=config_dir,
    )


def _subagent_start(config_dir: Path) -> None:
    hooks.handle_subagent_start(
        {
            "hook_event_name": "SubagentStart",
            "session_id": SESSION_ID,
            "transcript_path": MAIN,
            "agent_id": "aaa",
            "agent_type": "Explore",
        },
        config_dir=config_dir,
    )


def _subagent_stop(config_dir: Path) -> None:
    hooks.handle_subagent_stop(
        {
            "hook_event_name": "SubagentStop",
            "session_id": SESSION_ID,
            "transcript_path": MAIN,
            "agent_id": "aaa",
            "agent_transcript_path": CHILD,
            "stop_hook_active": False,
        },
        config_dir=config_dir,
    )


def _pre_bash(config_dir: Path) -> dict[str, Any]:
    return hooks.handle_pre_tool_use(
        {
            "hook_event_name": "PreToolUse",
            "session_id": SESSION_ID,
            "tool_name": "Bash",
            "tool_input": {"command": "id"},
            "transcript_path": MAIN,
        },
        config_dir=config_dir,
    )


def _requires_predecessor(kind: str) -> list[dict[str, Any]]:
    return [{
        "id": 1,
        "name": f"require-{kind}-before-exec",
        "enforcement_point": "step_execution",
        "rule_type": "step_directly_preceded_by",
        "params": {
            "required_kind": kind,
            "target_kinds": ["step.exec"],
        },
        "severity": "critical",
        "enabled": True,
    }]


def _denied(result: dict[str, Any]) -> bool:
    return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


class TestSubagentLifecycleWithinOneTask:
    def test_subagent_start_cannot_satisfy_task_start_predecessor(
        self, tmp_config_dir: Path
    ) -> None:
        _start_session(tmp_config_dir, _requires_predecessor("task.start"))
        _post(tmp_config_dir, "Read", {"file_path": "/parent"}, MAIN)
        assert _denied(_pre_bash(tmp_config_dir))

        _subagent_start(tmp_config_dir)

        assert _denied(_pre_bash(tmp_config_dir))

    def test_subagent_stop_cannot_satisfy_task_end_predecessor(
        self, tmp_config_dir: Path
    ) -> None:
        _start_session(tmp_config_dir, _requires_predecessor("task.end"))
        _post(tmp_config_dir, "Read", {"file_path": "/parent"}, MAIN)
        assert _denied(_pre_bash(tmp_config_dir))

        _subagent_start(tmp_config_dir)
        _subagent_stop(tmp_config_dir)

        assert _denied(_pre_bash(tmp_config_dir))
