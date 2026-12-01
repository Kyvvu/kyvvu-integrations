"""End-to-end integration test simulating a full Claude Code session.

Uses a real PolicyEngine with real rule functions, but mocks all HTTP.
Verifies the full hook lifecycle: SessionStart -> PreToolUse -> PostToolUse -> SessionEnd.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from kyvvu_claude import config as config_mod
from kyvvu_claude import session as session_mod
from kyvvu_claude.session_handlers import (
    handle_post_tool_use,
    handle_pre_tool_use,
    handle_session_end,
    handle_session_start,
)


def _write_config(config_dir: Path) -> config_mod.Config:
    """Write an initialized config to the temp directory."""
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test-123",
        agent_id="agent-integration",
        enforce=True,
        environment="development",
        risk_classification="limited",
    )
    config_mod.save(cfg, config_dir=config_dir)
    return cfg


def _write_policies(config_dir: Path) -> None:
    """Write a policy cache with a no-.env-writes policy.

    Negating ``field_matches_regex`` makes a '.env' path a violation.
    """
    policies: list[dict[str, Any]] = [
        {
            "id": 1,
            "name": "safe-file-paths",
            "enforcement_point": "step_execution",
            "rule_type": "not",
            "params": {
                "condition": {
                    "rule_type": "field_matches_regex",
                    "params": {"field": "properties.target.host", "pattern": r"\.env"},
                },
            },
            "severity": "critical",
            "enabled": True,
        },
    ]
    cache_path = config_dir / "policy_cache.json"
    cache_path.write_text(
        json.dumps({
            "fetched_at": "2099-01-01T00:00:00Z",
            "etag": "",
            "api_url": "http://localhost:8000",
            "policies": policies,
        })
    )


class TestFullSessionLifecycle:
    """Simulate a complete Claude Code session with policy evaluation."""

    def test_full_session(self, tmp_config_dir: Path, bind_scripted_serve) -> None:
        serve = bind_scripted_serve()
        _write_config(tmp_config_dir)
        _write_policies(tmp_config_dir)
        log_file = tmp_config_dir / "test_session.log"
        session_id = "integration-test-session"

        # 1. SessionStart -> opens the session's governed task on the serve
        result = handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": session_id, "source": "startup"},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert "hookSpecificOutput" in result
        assert "Compliance monitoring active" in result["hookSpecificOutput"]["additionalContext"]

        # 2. PreToolUse(Read, safe file) -> allowed
        result = handle_pre_tool_use(
            {"hook_event_name": "PreToolUse", "session_id": session_id, "tool_name": "Read",
             "tool_input": {"file_path": "/project/src/main.py"}},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert result == {}  # Allowed

        # 3. PostToolUse(Read) -> settled on the serve
        result = handle_post_tool_use(
            {"hook_event_name": "PostToolUse", "session_id": session_id, "tool_name": "Read",
             "tool_input": {"file_path": "/project/src/main.py"}, "tool_output": "def main(): pass"},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert result == {}
        assert any(st.get("step_name") == "Read" for st in serve.recorded)

        # 4. PreToolUse(Write, .env) -> blocked by policy on the serve
        result = handle_pre_tool_use(
            {"hook_event_name": "PreToolUse", "session_id": session_id, "tool_name": "Write",
             "tool_input": {"file_path": "/project/.env"}},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert "hookSpecificOutput" in result
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "safe-file-paths" in result["hookSpecificOutput"]["permissionDecisionReason"]

        # 5. PreToolUse(Bash, safe command) -> allowed
        result = handle_pre_tool_use(
            {"hook_event_name": "PreToolUse", "session_id": session_id, "tool_name": "Bash",
             "tool_input": {"command": "ls -la"}},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert result == {}

        # 6. PostToolUse(Bash) -> settled on the serve
        result = handle_post_tool_use(
            {"hook_event_name": "PostToolUse", "session_id": session_id, "tool_name": "Bash",
             "tool_input": {"command": "ls -la"}, "tool_output": "total 42\n-rw-r--r-- ..."},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert result == {}
        assert any(st.get("step_name") == "Bash" for st in serve.recorded)

        # 7. SessionEnd -> the session's task ends on the serve
        result = handle_session_end(
            {"hook_event_name": "SessionEnd", "session_id": session_id},
            config_dir=tmp_config_dir, log_file=log_file,
        )
        assert result == {}
        assert session_mod.load_session(session_id, config_dir=tmp_config_dir) is None
        # The close pairs with the task's ``task.end`` on the serve: the
        # export the serve delivers at ``end_task`` carries its terminator.
        ended = serve.ended_tasks
        assert len(ended) == 1, f"the session's task was not ended exactly once: {ended}"
        kinds = [b.get("kind") for b in serve.recorded_boundaries[ended[0]]]
        assert "task.end" in kinds, f"no task.end was recorded before the close: {kinds}"

