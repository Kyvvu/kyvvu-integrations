"""Claude Code registration and refresh use the platform's shared client behavior."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import pytest
from kyvvu_engine import KyvvuRunner

from tests.plain_runner import PlainCliRunner
from tests._platform_server import PlatformServer

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks
from kyvvu_claude.agent import DECLARED_TOOLS, register_agent
from kyvvu_claude.cli import app


AGENT_KEY = "claude-code-platform-test"
AGENT_ID = "agent_3f9c2a7b1d4e6f80"
OTHER_AGENT_ID = "agent_9a8b7c6d5e4f3210"
API_KEY = "KvKey-platform-test"
_REAL_FETCH_POLICIES = KyvvuRunner.fetch_policies


@pytest.fixture()
def platform() -> Iterator[PlatformServer]:
    server = PlatformServer()
    yield server
    server.close()


def _config(platform: PlatformServer, *, agent_id: str | None = None) -> config_mod.Config:
    return config_mod.Config(
        api_url=platform.url,
        api_key=API_KEY,
        agent_key=AGENT_KEY,
        agent_id=agent_id,
        log_location="none",
        incident_location="none",
        enforce=True,
    )


def _pre_tool_result(config_dir: Path, session_id: str) -> dict[str, Any]:
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": session_id,
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/README.md"},
    }
    return hooks.handle_hook(json.dumps(event), config_dir=config_dir)


def _pre_tool_decision(config_dir: Path, session_id: str) -> str:
    result = _pre_tool_result(config_dir, session_id)
    return result.get("hookSpecificOutput", {}).get("permissionDecision", "allow")


def test_registration_retries_a_server_error_and_shows_the_platform_owner(
    platform: PlatformServer, tmp_config_dir: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    platform.registration_replies = [
        (503, {"detail": "temporarily unavailable"}),
        (201, {"agent_id": AGENT_ID, "owner_id": "owner@kyvvu.com"}),
    ]
    cfg = _config(platform)

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        cfg.agent_id = register_agent(cfg, config_dir=tmp_config_dir)
        config_mod.save(cfg, config_dir=tmp_config_dir)
        status = PlainCliRunner().invoke(app, ["status"])

    assert cfg.agent_id == AGENT_ID
    assert "owner@kyvvu.com" in status.output
    assert len(platform.posts) == 2
    payload = platform.posts[0]
    assert payload["agent_key"] == AGENT_KEY
    assert payload["name"].startswith("Claude Code (")
    assert payload["declared_tools"] == DECLARED_TOOLS
    assert payload["metadata"]["integration"] == "kyvvu-claude"
    assert payload["metadata"]["hostname"]
    assert payload["metadata"]["username"]
    assert payload.get("owner_id") is None


def test_rotating_the_api_key_registers_the_agent_under_the_new_owner(
    platform: PlatformServer, tmp_config_dir: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    platform.registration_replies = [
        (201, {"agent_id": AGENT_ID, "owner_id": "old-owner@kyvvu.com"}),
        (201, {"agent_id": OTHER_AGENT_ID, "owner_id": "new-owner@kyvvu.com"}),
    ]
    cfg = _config(platform)

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        first_id = register_agent(cfg, config_dir=tmp_config_dir)
        cfg.api_key = "KvKey-platform-test-rotated"
        cfg.agent_id = register_agent(cfg, config_dir=tmp_config_dir)
        config_mod.save(cfg, config_dir=tmp_config_dir)
        status = PlainCliRunner().invoke(app, ["status"])

    assert first_id == AGENT_ID
    assert cfg.agent_id == OTHER_AGENT_ID
    assert "new-owner@kyvvu.com" in status.output
    assert "old-owner@kyvvu.com" not in status.output
    assert platform.post_authorizations == [
        f"Bearer {API_KEY}",
        "Bearer KvKey-platform-test-rotated",
    ]


def test_refresh_loads_every_policy_page_in_order(
    platform: PlatformServer, tmp_config_dir: Path,
) -> None:
    policies = [
        {
            "id": index,
            "name": f"approved-step-{index}",
            "enforcement_point": "step_execution",
            "rule_type": "field_in_list",
            "params": {"field": "step_name", "values": ["approved"]},
            "severity": "critical",
            "enabled": True,
        }
        for index in range(1, 1002)
    ]
    platform.policy_replies = [
        (200, policies[:1000], {"X-Kyvvu-Agent-Id": AGENT_ID}),
        (200, policies[1000:], {}),
    ]
    cfg = _config(platform, agent_id=AGENT_ID)

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        config_mod.save(cfg, config_dir=tmp_config_dir)
        refresh = PlainCliRunner().invoke(app, ["refresh"])

    cache = json.loads((tmp_config_dir / "policy_cache.json").read_text())
    assert refresh.exit_code == 0
    assert len(cache["policies"]) == 1001
    assert "1001 policies loaded" in refresh.output
    assert len(platform.gets) == 2
    first_query = parse_qs(urlsplit(str(platform.gets[0]["path"])).query)
    second_query = parse_qs(urlsplit(str(platform.gets[1]["path"])).query)
    assert first_query["skip"] == ["0"]
    assert second_query["skip"] == ["1000"]


def _allowing_read_policy() -> dict[str, Any]:
    return {
        "id": 1,
        "name": "allow-ordinary-reads",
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
    }


def test_not_modified_policy_cache_stays_bound_to_the_served_agent(
    platform: PlatformServer, tmp_config_dir: Path,
) -> None:
    platform.policy_replies = [
        (200, [_allowing_read_policy()], {
            "ETag": '"agent-policy-set"', "X-Kyvvu-Agent-Id": OTHER_AGENT_ID,
        }),
        (304, None, {}),
    ]
    cfg = _config(platform, agent_id=OTHER_AGENT_ID)

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        config_mod.save(cfg, config_dir=tmp_config_dir)
        first = PlainCliRunner().invoke(app, ["refresh"])
        allowed = _pre_tool_decision(tmp_config_dir, "served-agent")
        cfg.agent_id = AGENT_ID
        config_mod.save(cfg, config_dir=tmp_config_dir)
        second = PlainCliRunner().invoke(app, ["refresh"])
        denied = _pre_tool_result(tmp_config_dir, "another-agent")

    cache = json.loads((tmp_config_dir / "policy_cache.json").read_text())
    out = denied.get("hookSpecificOutput", {})
    assert first.exit_code == 0
    assert allowed == "allow"
    assert second.exit_code == 0
    assert out.get("permissionDecision") == "deny"
    assert OTHER_AGENT_ID in str(out.get("permissionDecisionReason", ""))
    assert AGENT_ID in str(out.get("permissionDecisionReason", ""))
    assert cache["agent_id"] == OTHER_AGENT_ID
    assert platform.gets[1]["if_none_match"] == '"agent-policy-set"'


def test_an_empty_answer_remains_configured_after_not_modified(
    platform: PlatformServer, tmp_config_dir: Path,
) -> None:
    platform.policy_replies = [
        (200, [], {"ETag": '"empty-set"', "X-Kyvvu-Agent-Id": AGENT_ID}),
        (304, None, {}),
    ]
    cfg = _config(platform, agent_id=AGENT_ID)

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        config_mod.save(cfg, config_dir=tmp_config_dir)
        before = _pre_tool_decision(tmp_config_dir, "before-fetch")
        first = PlainCliRunner().invoke(app, ["refresh"])
        second = PlainCliRunner().invoke(app, ["refresh"])
        after = _pre_tool_decision(tmp_config_dir, "after-fetch")

    cache = json.loads((tmp_config_dir / "policy_cache.json").read_text())
    assert before == "deny"
    assert first.exit_code == 0
    assert "none configured for this agent" in first.output
    assert second.exit_code == 0
    assert "none configured for this agent" in second.output
    assert after == "allow"
    assert cache["fetch_outcome"] == "success"
    assert cache["agent_id"] == AGENT_ID
    assert platform.gets[1]["if_none_match"] == '"empty-set"'


def test_unloadable_platform_answer_is_unavailable_without_a_prior_cache(
    platform: PlatformServer, tmp_config_dir: Path,
) -> None:
    platform.policy_replies = [
        (200, [{
            "id": 1,
            "name": "unknown-rule",
            "enforcement_point": "step_execution",
            "rule_type": "rule_from_a_newer_engine",
            "params": {},
            "severity": "critical",
            "enabled": True,
        }], {"X-Kyvvu-Agent-Id": AGENT_ID}),
    ]
    cfg = _config(platform, agent_id=AGENT_ID)
    cache_path = tmp_config_dir / "policy_cache.json"
    assert not cache_path.exists()

    with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
        config_mod.save(cfg, config_dir=tmp_config_dir)
        refresh = PlainCliRunner().invoke(app, ["refresh"])
        denied = _pre_tool_result(tmp_config_dir, "failed-first-fetch")

    cache = json.loads(cache_path.read_text())
    out = denied.get("hookSpecificOutput", {})
    assert refresh.exit_code == 1
    assert "Policy refresh failed" in refresh.output
    assert cache["fetch_outcome"] == "failed"
    assert cache["policies"] == []
    assert out.get("permissionDecision") == "deny"
    assert "NOT ENFORCING" in str(out.get("permissionDecisionReason", ""))


def test_session_start_keeps_a_successful_fetch_available_to_later_hooks(
    platform: PlatformServer, tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    platform.policy_replies = [
        (200, [], {"X-Kyvvu-Agent-Id": AGENT_ID}),
    ]
    cfg = _config(platform, agent_id=AGENT_ID)
    config_mod.save(cfg, config_dir=tmp_config_dir)
    cache_path = tmp_config_dir / "policy_cache.json"
    original_replace = os.replace
    cache_replacements = 0

    def cache_becomes_unwritable(source: str | os.PathLike[str], destination: str | os.PathLike[str]) -> None:
        nonlocal cache_replacements
        if Path(destination) == cache_path:
            cache_replacements += 1
            if cache_replacements > 1:
                raise PermissionError("policy cache became unwritable after the fetch")
        original_replace(source, destination)

    bind_scripted_serve()
    event = {"hook_event_name": "SessionStart", "session_id": "one-cache-write", "source": "startup"}
    with (
        patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES),
        patch("os.replace", side_effect=cache_becomes_unwritable),
    ):
        started = hooks.handle_hook(json.dumps(event), config_dir=tmp_config_dir)

    decision = _pre_tool_decision(tmp_config_dir, "one-cache-write")
    cache = json.loads(cache_path.read_text())
    context = started.get("hookSpecificOutput", {}).get("additionalContext", "")
    assert len(platform.gets) == 1
    assert cache["fetch_outcome"] == "success"
    assert cache["agent_id"] == AGENT_ID
    assert "none configured for this agent" in context
    assert decision == "allow"
