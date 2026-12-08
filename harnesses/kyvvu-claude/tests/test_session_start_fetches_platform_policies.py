"""SessionStart loads the platform's current policy set before the first tool call.

SessionStart is the one hook that fetches policies; every later hook reads the
cache it left. These tests opt out of the suite-wide fetch stub
(``real_policy_fetch``) and point the configuration at a local platform, so
what they see is what a session would really load.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._platform_server import PlatformServer

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks, policy_cache

ROOT = Path(__file__).resolve().parents[3]
BUNDLED_MANIFEST = ROOT / "harnesses/kyvvu-claude" / "kyvvu_claude" / "manifests" / "claude-code-safety.yaml"

AGENT_ID = "agent_3f9c2a7b1d4e6f80"
AGENT_KEY = "claude-code-session-start-fetch"
API_KEY = "KvKey-session-start-fetch"
_MARKER_POLICY = "No platform-assigned marker command"
_MARKER_COMMAND = "echo kyvvu-platform-assigned-marker"


def _manifest_policies() -> list[dict[str, Any]]:
    manifest = yaml.safe_load(BUNDLED_MANIFEST.read_text(encoding="utf-8"))
    return [
        {**policy, "id": index, "enabled": True, "manifest_name": manifest["name"]}
        for index, policy in enumerate(manifest["policies"], start=1)
    ]


def _marker_policy(policy_id: int) -> dict[str, Any]:
    return {
        "id": policy_id,
        "name": _MARKER_POLICY,
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {"condition": {
            "rule_type": "field_matches_regex",
            "params": {"field": "properties.command", "pattern": "kyvvu-platform-assigned-marker"},
        }},
        "severity": "critical",
        "enabled": True,
    }


@pytest.fixture()
def platform() -> Iterator[PlatformServer]:
    server = PlatformServer()
    yield server
    server.close()


def _hook(config_dir: Path, event: dict[str, Any]) -> dict[str, Any]:
    return hooks.handle_hook(json.dumps(event), config_dir=config_dir)


@pytest.mark.real_policy_fetch
def test_a_policy_assigned_on_the_platform_after_setup_applies_from_the_next_session(
    platform: PlatformServer, tmp_config_dir: Path,
) -> None:
    config = config_mod.Config(
        api_url=platform.url, api_key=API_KEY, agent_key=AGENT_KEY, agent_id=AGENT_ID,
        enforce=True, log_location="none", incident_location="none",
        environment="development",
    )
    config_mod.save(config, config_dir=tmp_config_dir)
    policy_cache.write(
        _manifest_policies(), tmp_config_dir,
        api_url=platform.url, agent_id=AGENT_ID, agent_key=AGENT_KEY,
    )
    served = _manifest_policies()
    served.append(_marker_policy(len(served) + 1))
    platform.policy_replies = [(200, served, {"X-Kyvvu-Agent-Id": AGENT_ID})]

    _hook(tmp_config_dir, {
        "hook_event_name": "SessionStart", "session_id": "fetch",
        "cwd": "/Users/dev/project", "source": "startup",
    })
    response = _hook(tmp_config_dir, {
        "hook_event_name": "PreToolUse", "session_id": "fetch",
        "cwd": "/Users/dev/project", "tool_name": "Bash",
        "tool_input": {"command": _MARKER_COMMAND},
    })

    assert platform.gets, "SessionStart did not ask the platform for policies"
    output = response.get("hookSpecificOutput", {})
    assert output.get("permissionDecision") == "deny"
    assert _MARKER_POLICY in output.get("permissionDecisionReason", "")
