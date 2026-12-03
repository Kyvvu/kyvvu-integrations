"""The hook evaluates every tool call against the tools the agent declared.

The bundled OWASP baseline's allowlist policy fails closed on an empty list.
Before declared-tool enforcement the hook never passed the declared tools to the engine, so every
resource, exec and credential call was denied in enforce mode.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kyvvu_claude import config, session_handlers as hooks, policy_cache
from kyvvu_claude.agent import DECLARED_TOOLS
from kyvvu_claude.mapper import map_tool_to_behavior

# Verbatim from kyvvu-baseline/the integration example manifests/owasp-agentic-default.yaml,
# which every agent is assigned at registration.
_ALLOWLIST_POLICY = {
    "id": 1,
    "name": "Tool calls must be in the declared allowlist",
    "enforcement_point": "step_execution",
    "rule_type": "step_name_in_allowlist",
    "params": {
        "agent_field": "declared_tools",
        "target_kinds": ["step.resource", "step.exec", "step.credential"],
    },
    "severity": "critical",
    "enabled": True,
}


@pytest.fixture(autouse=True)
def _serve(bind_scripted_serve) -> None:
    """Route the hooks through the scripted session serve (no in-process runner)."""
    bind_scripted_serve()


@pytest.fixture()
def enforcing_allowlist(tmp_config_dir: Path) -> Path:
    config.save(
        config.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-123",
            agent_id="agent-test-id",
            enforce=True,
            log_location="none",
            incident_location="none",
            environment="development",
        ),
        config_dir=tmp_config_dir,
    )
    policy_cache.write([_ALLOWLIST_POLICY], tmp_config_dir)
    return tmp_config_dir


def _pre_tool_use(config_dir: Path, tool_name: str, tool_input: dict) -> dict:
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": f"allowlist-{tool_name}",
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    return hooks.handle_hook(json.dumps(event), config_dir=config_dir)


def _denied(result: dict) -> bool:
    return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Read", {"file_path": "/project/main.py"}),
        ("Bash", {"command": "ls"}),
        ("WebFetch", {"url": "https://example.com", "prompt": "summarise"}),
        ("Skill", {"skill": "review"}),
    ],
)
def test_declared_tool_is_not_denied_by_the_allowlist(
    enforcing_allowlist: Path, tool_name: str, tool_input: dict
) -> None:
    assert not _denied(_pre_tool_use(enforcing_allowlist, tool_name, tool_input))


def test_undeclared_tool_is_still_denied(enforcing_allowlist: Path) -> None:
    result = _pre_tool_use(enforcing_allowlist, "mcp__github__delete_repo", {"repo": "x"})
    assert _denied(result)
    assert "declared allowlist" in result["hookSpecificOutput"]["permissionDecisionReason"]


def test_every_allowlist_governed_tool_in_the_template_is_declared() -> None:
    """A tool the template maps to a governed kind must be declared, or it is denied."""
    governed = {"step.resource", "step.exec", "step.credential"}
    for name in DECLARED_TOOLS:
        assert map_tool_to_behavior(name, {}, "task", 1).step_name == name
    for name in ("Skill", "ToolSearch", "TaskCreate", "ListMcpResourcesTool"):
        assert name in DECLARED_TOOLS
    undeclared = [
        name
        for name in ("Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Skill")
        if map_tool_to_behavior(name, {}, "task", 1).kind.value in governed
        and name not in DECLARED_TOOLS
    ]
    assert undeclared == []
