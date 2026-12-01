"""A rule error cannot permit a tool call that another policy denies."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from kyvvu_engine.rules import PolicyRule

from kyvvu_claude import config, session_handlers as hooks, policy_cache


def test_open_failure_mode_still_denies_when_a_later_critical_policy_violates(
    tmp_config_dir: Path,
) -> None:
    config.save(
        config.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-123",
            agent_id="agent-test-id",
            enforce=True,
            fail_mode="open",
            log_location="none",
            incident_location="none",
            environment="development",
        ),
        config_dir=tmp_config_dir,
    )
    policy_cache.write(
        [
            {
                "id": 1,
                "name": "broken-low-rule",
                "enforcement_point": "step_execution",
                "rule_type": "field_matches_regex",
                "params": {"field": "step_name", "pattern": ".*"},
                "severity": "low",
                "enabled": True,
            },
            {
                "id": 2,
                "name": "deny-missing-marker",
                "enforcement_point": "step_execution",
                "rule_type": "field_not_empty",
                "params": {"field": "required_marker"},
                "severity": "critical",
                "enabled": True,
            },
        ],
        tmp_config_dir,
    )

    def raise_from_rule(*_args, **_kwargs):
        raise RuntimeError("deliberate rule failure")

    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "rule-error-session",
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/readme.txt"},
    }
    with patch.dict(
        PolicyRule._registry["field_matches_regex"], {"function": raise_from_rule}
    ):
        result = hooks.handle_hook(json.dumps(event), config_dir=tmp_config_dir)

    output = result["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny"
