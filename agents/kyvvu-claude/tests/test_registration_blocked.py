# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""A blocked registration denies under ``enforce``, like an unavailable set (#772).

The engine puts a runner whose registration violates a blocking policy into
the registration-blocked state (``PolicyStatus.registration_blocked``). This
package maps it the way it maps :class:`~kyvvu_claude.policy_state.UnavailableCause`:
not governed, unavailable, with its own cause and remedy, so a ``PreToolUse``
under ``enforce`` denies and monitor mode logs ``UNCHECKED``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from kyvvu_engine import EvalContext, KyvvuRunner, KyvvuSettings
from kyvvu_engine.schemas import PolicyLoadState, PolicyStatus

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks, policy_cache, policy_state
from kyvvu_claude.policy_cache import FetchOutcome

_OWNER_CRITICAL: dict[str, Any] = {
    "id": 3,
    "name": "owner required",
    "enforcement_point": "agent_registration",
    "rule_type": "field_not_empty",
    "params": {"field": "owner_id"},
    "severity": "critical",
    "enabled": True,
}


def _blocked_status() -> PolicyStatus:
    return PolicyStatus(
        load_state=PolicyLoadState.enforcing,
        policy_count=1,
        registration_blocked_by=["owner required"],
    )


def _config(config_dir: Path, *, enforce: bool) -> config_mod.Config:
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        log_location="none",
        incident_location="none",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        agent_key="claude-code-test",
        enforce=enforce,
    )
    config_mod.save(cfg, config_dir=config_dir)
    return cfg


def _pre_tool_use() -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "session-1",
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/src/main.py"},
    }


def test_a_blocked_registration_is_unavailable_with_its_own_cause() -> None:
    outcome = policy_state.enforcing(_blocked_status())

    assert outcome.cause is policy_state.UnavailableCause.registration_blocked
    assert outcome.registration_blocked
    assert not outcome.governed
    assert outcome.unavailable
    warning = policy_state.enforcement_warning(outcome)
    assert warning is not None and "owner required" in warning
    assert "registration is blocked" in policy_state.deny_reason(outcome)
    assert "REGISTRATION BLOCKED" in policy_state.summary(outcome)
    assert policy_state.unchecked_reason(outcome).startswith("registration_blocked")


def test_a_cache_load_into_a_blocked_runner_maps_to_registration_blocked(
    tmp_config_dir: Path,
) -> None:
    runner = KyvvuRunner(settings=KyvvuSettings(
        policies=[], log_location="none", incident_location="none", sweep_enabled=False,
    ))
    try:
        runner.evaluate_registration({"name": "Claude Code"}, EvalContext(agent_id="agent-1"))
        policy_cache.write([_OWNER_CRITICAL], tmp_config_dir, outcome=FetchOutcome.success)

        outcome = policy_state.load_from_cache(
            runner, policy_cache.read(tmp_config_dir), agent_id="agent-1"
        )
    finally:
        runner.stop()

    assert outcome.status.registration_blocked_by == ["owner required"]
    assert outcome.cause is policy_state.UnavailableCause.registration_blocked
    assert outcome.unavailable


def test_pre_tool_use_under_enforce_denies_a_blocked_registration(
    tmp_config_dir: Path,
) -> None:
    _config(tmp_config_dir, enforce=True)
    log_file = tmp_config_dir / "session.log"
    with patch.object(
        hooks, "_policy_outcome", return_value=policy_state.enforcing(_blocked_status()),
    ):
        result = hooks.handle_pre_tool_use(
            _pre_tool_use(), config_dir=tmp_config_dir, log_file=log_file,
        )

    out = result["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    assert "owner required" in out["permissionDecisionReason"]
    assert "BLOCKED" in log_file.read_text()


def test_pre_tool_use_in_monitor_mode_logs_a_blocked_registration_unchecked(
    tmp_config_dir: Path,
) -> None:
    _config(tmp_config_dir, enforce=False)
    log_file = tmp_config_dir / "session.log"
    with patch.object(
        hooks, "_policy_outcome", return_value=policy_state.enforcing(_blocked_status()),
    ):
        result = hooks.handle_pre_tool_use(
            _pre_tool_use(), config_dir=tmp_config_dir, log_file=log_file,
        )

    assert result == {}
    log_text = log_file.read_text()
    assert "UNCHECKED" in log_text
    assert "registration_blocked" in log_text

