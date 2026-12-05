"""Configured hook failures must produce a decision before a tool runs."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from kyvvu_engine.schemas import PolicyLoadState, PolicyStatus

from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation, session_handlers as hooks, policy_cache
from kyvvu_claude.policy_cache import FetchOutcome
from kyvvu_claude.policy_state import LoadOutcome


def _save_hook_config(
    config_dir: Path,
    *,
    fail_mode: str,
    initialized: bool = True,
    enforce: bool = True,
) -> None:
    """Persist the mode as a user would set it in config.json."""
    config_mod.save(
        config_mod.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-123",
            agent_id="agent-test-id" if initialized else None,
            enforce=enforce,
            environment="development",
        ),
        config_dir=config_dir,
    )
    config_file = config_dir / "config.json"
    saved = json.loads(config_file.read_text())
    saved["fail_mode"] = fail_mode
    config_file.write_text(json.dumps(saved))


def _pre_tool_event() -> dict[str, object]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "fail-mode-session",
        "tool_name": "Read",
        "tool_input": {"file_path": "/tmp/example.txt"},  # noqa: S108 - literal path is test input, not a temporary file created here
    }


def _deny_reason(result: dict[str, object]) -> str:
    output = result["hookSpecificOutput"]
    assert isinstance(output, dict)
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny"
    reason = output["permissionDecisionReason"]
    assert isinstance(reason, str) and reason
    return reason


class TestFailModeConfiguration:
    def test_existing_configs_default_to_open(self, tmp_config_dir: Path) -> None:
        (tmp_config_dir / "config.json").write_text(
            json.dumps({"agent_id": "agent-test-id", "enforce": True})
        )

        assert config_mod.load(config_dir=tmp_config_dir).fail_mode == "open"

    def test_closed_mode_survives_save_and_load(self, tmp_config_dir: Path) -> None:
        config_mod.save(config_mod.Config(fail_mode="closed"), config_dir=tmp_config_dir)

        assert config_mod.load(config_dir=tmp_config_dir).fail_mode == "closed"

    @pytest.mark.parametrize("invalid_mode", ["", "deny", "CLOSED"])
    def test_unknown_fail_modes_are_rejected(self, invalid_mode: str) -> None:
        with pytest.raises(ValueError, match="fail_mode"):
            config_mod.Config(fail_mode=invalid_mode)


class TestPreToolUseEvaluationFailures:
    @pytest.mark.parametrize(
        ("fail_mode", "enforce"),
        [("open", True), ("closed", True), ("closed", False)],
    )
    def test_evaluation_failure_follows_configured_mode(
        self, tmp_config_dir: Path, fail_mode: str, enforce: bool
    ) -> None:
        _save_hook_config(tmp_config_dir, fail_mode=fail_mode, enforce=enforce)
        runner = Mock()
        runner.evaluate.side_effect = RuntimeError("evaluation exploded")
        governed = LoadOutcome(
            status=PolicyStatus(load_state=PolicyLoadState.enforcing, policy_count=1)
        )

        with patch.object(evaluation, "build_runner", return_value=runner), patch.object(
            hooks, "_policy_outcome", return_value=governed
        ):
            result = hooks.handle_hook(
                stdin_data=json.dumps(_pre_tool_event()), config_dir=tmp_config_dir
            )

        # The governed cached set is applied to the call; the evaluation
        # exploding is the governed fail-closed verdict, which denies under
        # enforce and allows (UNCHECKED) in monitor mode.
        if enforce:
            reason = _deny_reason(result).lower()
            assert "could not be applied" in reason
        else:
            assert result == {}


class TestPreToolUseWithoutPolicies:
    @pytest.mark.parametrize("enforce", [True, False])
    def test_closed_mode_denies_when_policy_source_returns_empty_set(
        self, tmp_config_dir: Path, enforce: bool
    ) -> None:
        _save_hook_config(tmp_config_dir, fail_mode="closed", enforce=enforce)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)

        result = hooks.handle_hook(
            stdin_data=json.dumps(_pre_tool_event()), config_dir=tmp_config_dir
        )

        assert result == {}


class TestPreToolUseHookFailures:
    @pytest.mark.parametrize("enforce", [True, False])
    def test_handler_exception_uses_enforce_even_in_closed_mode(
        self, tmp_config_dir: Path, enforce: bool
    ) -> None:
        _save_hook_config(tmp_config_dir, fail_mode="closed", enforce=enforce)

        with patch.object(
            hooks, "handle_pre_tool_use", side_effect=RuntimeError("handler exploded")
        ):
            result = hooks.handle_hook(
                stdin_data=json.dumps(_pre_tool_event()), config_dir=tmp_config_dir
            )

        assert 'no verdict' in json.dumps(result)
        if enforce:
            assert 'handler exploded' in _deny_reason(result).lower()
        else:
            assert 'systemMessage' in result

    def test_handler_exception_denies_in_enforce_open_mode(self, tmp_config_dir: Path) -> None:
        _save_hook_config(tmp_config_dir, fail_mode="open")

        with patch.object(
            hooks, "handle_pre_tool_use", side_effect=RuntimeError("handler exploded")
        ):
            result = hooks.handle_hook(
                stdin_data=json.dumps(_pre_tool_event()), config_dir=tmp_config_dir
            )

        assert "no verdict" in _deny_reason(result)

    def test_uninitialized_config_denies_in_closed_mode(
        self, tmp_config_dir: Path
    ) -> None:
        _save_hook_config(tmp_config_dir, fail_mode="closed", initialized=False)

        result = hooks.handle_hook(
            stdin_data=json.dumps(_pre_tool_event()), config_dir=tmp_config_dir
        )

        reason = _deny_reason(result).lower()
        assert "initializ" in reason or "config" in reason

    @pytest.mark.parametrize(
        ("hook_name", "handler_name"),
        [
            ("PostToolUse", "handle_post_tool_use"),
            ("SessionStart", "handle_session_start"),
            ("SessionEnd", "handle_session_end"),
            ("SubagentStart", "handle_subagent_start"),
            ("SubagentStop", "handle_subagent_stop"),
        ],
    )
    def test_other_handler_exceptions_report_no_verdict(
        self, tmp_config_dir: Path, hook_name: str, handler_name: str
    ) -> None:
        _save_hook_config(tmp_config_dir, fail_mode="closed")
        event = {"hook_event_name": hook_name, "session_id": "fail-mode-session"}

        with patch.object(
            hooks, handler_name, side_effect=RuntimeError("nonblocking hook exploded")
        ):
            result = hooks.handle_hook(
                stdin_data=json.dumps(event), config_dir=tmp_config_dir
            )

        assert 'no verdict' in json.dumps(result)
        if hook_name == 'SessionStart':
            assert result['continue'] is False
        else:
            assert 'systemMessage' in result
