"""Tests for kyvvu_claude.hooks — hook dispatch and stdin/stdout contract.

Post-redesign, hooks keep no on-disk journal: the session's ``kyvvu-serve``
owns history, evaluation, record and export. These tests exercise the hook
side of that contract — the decision mapping, the routing, and the absence
of any hook-held history — through the scripted serve in ``conftest.py``.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu_claude import config as config_mod
from kyvvu_claude import session as session_mod
from kyvvu_claude.session_handlers import (
    handle_hook,
    handle_post_tool_use,
    handle_pre_tool_use,
    handle_session_end,
    handle_session_start,
)

# Re-export the scripted-serve fixture for this module's tests.
from .conftest import ScriptedServe  # noqa: F401  (fixture)


from kyvvu_engine.io.runner import KyvvuRunner

_REAL_FETCH_POLICIES = KyvvuRunner.fetch_policies


@pytest.fixture(autouse=True)
def _successful_empty_fetch():
    from kyvvu_engine import PlatformClient
    from kyvvu_claude import policy_cache

    def fetch(client, *_):
        envelope = policy_cache.read(Path(client.settings.policy_cache_path).parent)
        return envelope.policies or [], "agent-test-id", ""

    with patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES), patch.object(
        PlatformClient, "_fetch_policy_pages", fetch
    ):
        yield


@pytest.fixture()
def initialized_config(tmp_config_dir: Path) -> config_mod.Config:
    """Save an initialized config and return it."""
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        enforce=True,
        environment="development",
        risk_classification="limited",
    )
    config_mod.save(cfg, config_dir=tmp_config_dir)
    return cfg


@pytest.fixture()
def monitor_config(tmp_config_dir: Path) -> config_mod.Config:
    """Save a monitor-mode (enforce=False) config and return it."""
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        enforce=False,
        environment="development",
        risk_classification="limited",
    )
    config_mod.save(cfg, config_dir=tmp_config_dir)
    return cfg


def _write_policy_cache(
    config_dir: Path,
    policies: list[dict[str, Any]],
) -> None:
    """Write a policy cache file."""
    from kyvvu_claude import policy_cache

    policy_cache.write(policies, config_dir, agent_id="agent-test-id")


def _blocking_policy() -> list[dict[str, Any]]:
    """Return a policy that blocks writes to .env files."""
    return [
        {
            "id": 1,
            "name": "no-env-writes",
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


def _warn_policy() -> list[dict[str, Any]]:
    """Return a warn-level policy (non-critical severity → ``Action.warn``)."""
    return [
        {
            "id": 2,
            "name": "warn-on-env-writes",
            "enforcement_point": "step_execution",
            "rule_type": "not",
            "params": {
                "condition": {
                    "rule_type": "field_matches_regex",
                    "params": {"field": "properties.target.host", "pattern": r"\.env"},
                },
            },
            "severity": "high",
            "enabled": True,
        },
    ]


class TestSessionStartHook:
    """SessionStart hook handler tests."""

    def test_uuid_session_start_via_dispatch(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        session_id = str(uuid.uuid4())
        result = handle_hook(
            json.dumps({
                "hook_event_name": "SessionStart", "session_id": session_id,
                "source": "startup",
            }),
            config_dir=tmp_config_dir,
        )
        assert "hookSpecificOutput" in result
        assert session_mod.load_session(session_id, tmp_config_dir) is not None

    def test_startup_creates_session_with_banner(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        event = {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}
        result = handle_session_start(event, config_dir=tmp_config_dir)
        assert "hookSpecificOutput" in result
        output = result["hookSpecificOutput"]
        assert "[kyvvu]" in output["additionalContext"]
        assert "Compliance monitoring active" in output["additionalContext"]
        # Session state holds identity/correlation only — no history.
        state = session_mod.load_session("s1", config_dir=tmp_config_dir)
        assert state is not None
        assert not hasattr(state, "history")
        assert state.task_id

    def test_clear_delivery_with_same_session_id_reuses_task(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s2", "source": "startup"},
            config_dir=tmp_config_dir,
        )
        state1 = session_mod.load_session("s2", config_dir=tmp_config_dir)
        assert state1 is not None
        task_id_1 = state1.task_id

        handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s2", "source": "clear"},
            config_dir=tmp_config_dir,
        )
        state2 = session_mod.load_session("s2", config_dir=tmp_config_dir)
        assert state2 is not None
        assert state2.task_id == task_id_1

    def test_clear_delivery_does_not_close_the_existing_task(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        """A SessionStart source cannot discard the rule history of the same id."""
        _write_policy_cache(tmp_config_dir, [])
        _, serve = scripted_serve
        handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s-clear", "source": "startup"},
            config_dir=tmp_config_dir,
        )
        before = session_mod.load_session("s-clear", config_dir=tmp_config_dir)
        assert before is not None

        handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s-clear", "source": "clear"},
            config_dir=tmp_config_dir,
        )

        assert before.task_id not in serve.ended_tasks
        after = session_mod.load_session("s-clear", config_dir=tmp_config_dir)
        assert after is not None
        assert after.task_id == before.task_id

    def test_resume_reuses_the_open_task(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s-res", "source": "startup"},
            config_dir=tmp_config_dir,
        )
        before = session_mod.load_session("s-res", config_dir=tmp_config_dir)
        assert before is not None

        result = handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s-res", "source": "resume"},
            config_dir=tmp_config_dir,
        )

        assert "hookSpecificOutput" in result
        after = session_mod.load_session("s-res", config_dir=tmp_config_dir)
        assert after is not None
        assert after.task_id == before.task_id

    def test_uninitialized_returns_empty(self, tmp_config_dir: Path) -> None:
        event = {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}
        result = handle_session_start(event, config_dir=tmp_config_dir)
        assert result == {}


class TestPreToolUseHook:
    """PreToolUse hook handler tests — the decision mapping off the serve."""

    def test_allow_when_no_policies(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}

    def test_deny_when_policy_blocks_and_enforce(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, _blocking_policy())
        _, serve = scripted_serve
        serve.action = "block"
        serve.policy_name = "no-env-writes"
        serve.policy_severity = "critical"
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Write",
            "tool_input": {"file_path": "/project/.env"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert "hookSpecificOutput" in result
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "no-env-writes" in result["hookSpecificOutput"]["permissionDecisionReason"]

    def test_allow_when_policy_blocks_but_monitor_mode(
        self, tmp_config_dir: Path, monitor_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, _blocking_policy())
        _, serve = scripted_serve
        serve.action = "block"
        serve.policy_name = "no-env-writes"
        serve.policy_severity = "critical"
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Write",
            "tool_input": {"file_path": "/project/.env"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}  # monitor mode: recorded, not denied

    def test_allow_non_matching_tool(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, _blocking_policy())
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Read",
            "tool_input": {"file_path": "/project/main.py"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}

    def test_uninitialized_denies_under_enforce_default(self, tmp_config_dir: Path) -> None:
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_uninitialized_monitor_mode_allows(self, tmp_config_dir: Path) -> None:
        config_mod.save(
            config_mod.Config(enforce=False, fail_mode="open"), tmp_config_dir
        )
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}

    def test_hook_writes_no_session_state(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        """A tool hook never fabricates session state of its own.

        Post-redesign a tool hook opens nothing: a session that never went
        through SessionStart names no task and its serve has none open, so
        the hook cannot manufacture the correlation the serve governs by.
        With no usable policies for the agent the call is simply unchecked
        (allowed) -- and the hook still wrote no session file.
        """
        _write_policy_cache(tmp_config_dir, [])
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "new-session",
            "tool_name": "Bash",
            "tool_input": {"command": "echo hello"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}
        # Any session file the routing left holds identity/correlation only:
        # no history, no pending export (acceptance criterion 2).
        state = session_mod.load_session("new-session", config_dir=tmp_config_dir)
        assert state is None or (not hasattr(state, "history") and not hasattr(state, "pending_export"))

    def test_warn_decision_asks(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        """A high warn becomes a Claude Code ``ask`` under enforce."""
        _write_policy_cache(tmp_config_dir, _warn_policy())
        _, serve = scripted_serve
        serve.action = "warn"
        serve.policy_name = "warn-on-env-writes"
        serve.policy_severity = "high"
        session_mod.create_session("s-warn", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PreToolUse",
            "session_id": "s-warn",
            "tool_name": "Write",
            "tool_input": {"file_path": "/project/.env"},
        }
        result = handle_pre_tool_use(event, config_dir=tmp_config_dir)
        output = result["hookSpecificOutput"]
        assert output["permissionDecision"] == "ask"
        assert "warn-on-env-writes" in output["permissionDecisionReason"]


class TestPostToolUseHook:
    """PostToolUse hook handler tests — recording on the serve, no journal."""

    def test_records_step_on_the_serve(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _, serve = scripted_serve
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = {
            "hook_event_name": "PostToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
            "tool_output": "total 42\n...",
        }
        result = handle_post_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}
        # The step reached the serve exactly once, tagged for the engine exporter.
        assert len(serve.recorded) == 1
        step = serve.recorded[0]
        assert step["step_name"] == "Bash"
        # Session state holds no history.
        state = session_mod.load_session("s1", config_dir=tmp_config_dir)
        assert state is not None
        assert not hasattr(state, "history")

    def test_uninitialized_returns_empty(self, tmp_config_dir: Path) -> None:
        event = {
            "hook_event_name": "PostToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
        result = handle_post_tool_use(event, config_dir=tmp_config_dir)
        assert result == {}


class TestSessionEndHook:
    """SessionEnd hook handler tests."""

    def test_ends_session_with_task_end(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _, serve = scripted_serve
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        state = session_mod.load_session("s1", config_dir=tmp_config_dir)
        assert state is not None
        task_id = state.task_id
        event = {"hook_event_name": "SessionEnd", "session_id": "s1"}
        result = handle_session_end(event, config_dir=tmp_config_dir)
        assert result == {}
        assert session_mod.load_session("s1", config_dir=tmp_config_dir) is None
        # The task was ended on the serve exactly once, and its ``task.end``
        # boundary was recorded before the close: ``end_task`` exports only
        # what was recorded, so the boundary the platform retains is this one.
        assert serve.ended_tasks == [task_id]
        kinds = [b.get("kind") for b in serve.recorded_boundaries[task_id]]
        assert kinds == ["task.end"], (
            f"the close must record the task's task.end, nothing else: {kinds}"
        )


class TestHookDispatch:
    """Main dispatch function tests."""

    def test_unknown_hook_returns_empty(self, tmp_config_dir: Path) -> None:
        event = json.dumps({"hook_event_name": "SomeFutureHook"})
        result = handle_hook(stdin_data=event, config_dir=tmp_config_dir)
        assert result == {}

    def test_invalid_json_returns_empty(self, tmp_config_dir: Path) -> None:
        result = handle_hook(stdin_data="not json at all", config_dir=tmp_config_dir)
        assert result == {}

    def test_exception_in_handler_denies_under_enforce(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config
    ) -> None:
        """Handler failures are a no-verdict denial under enforce."""
        event = json.dumps({
            "hook_event_name": "PreToolUse",
            "session_id": "s1",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        })
        with patch("kyvvu_claude.session_handlers.handle_pre_tool_use", side_effect=RuntimeError("boom")):
            result = handle_hook(stdin_data=event, config_dir=tmp_config_dir)
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "no verdict" in result["hookSpecificOutput"]["permissionDecisionReason"]

    def test_dispatches_to_session_start(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        _write_policy_cache(tmp_config_dir, [])
        event = json.dumps({
            "hook_event_name": "SessionStart",
            "session_id": "dispatch-test",
            "source": "startup",
        })
        result = handle_hook(stdin_data=event, config_dir=tmp_config_dir)
        assert "hookSpecificOutput" in result

    def test_dispatches_to_post_tool_use(
        self, tmp_config_dir: Path, initialized_config: config_mod.Config,
        scripted_serve: tuple[Path, ScriptedServe],
    ) -> None:
        session_mod.create_session("s1", config_dir=tmp_config_dir)
        event = json.dumps({
            "hook_event_name": "PostToolUse",
            "session_id": "s1",
            "tool_name": "Read",
            "tool_input": {"file_path": "/tmp/test.py"},  # noqa: S108 - literal path is test input, not a temporary file created here
        })
        result = handle_hook(stdin_data=event, config_dir=tmp_config_dir)
        assert result == {}
