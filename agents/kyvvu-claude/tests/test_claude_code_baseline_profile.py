"""A Claude Code agent's default policies let it work and still stop the dangerous calls (#787).

The platform gives an agent registered by kyvvu-claude the ``claude-code``
baseline profile: Claude Code Safety plus EU AI Act minimal, in place of the
OWASP template, whose "Code execution requires a preceding gate" denied every
Bash call. These are the bundled copies the platform applies, driven through
the real hook in enforce mode.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from kyvvu_claude import config, session_handlers as hooks, policy_cache

ROOT = Path(__file__).resolve().parents[3]
PROFILE = [
    ROOT / "agents/kyvvu-claude/kyvvu_claude/manifests/claude-code-safety.yaml",
]


@pytest.fixture()
def profile_enforced(tmp_config_dir: Path) -> Path:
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
    policies = []
    for path in PROFILE:
        manifest = yaml.safe_load(path.read_text())
        for policy in manifest["policies"]:
            policies.append(
                {**policy, "id": len(policies) + 1, "enabled": True,
                 "manifest_name": manifest["name"]}
            )
    policy_cache.write(policies, tmp_config_dir)
    return tmp_config_dir


def _decision(config_dir: Path, tool_name: str, tool_input: dict, session: str) -> str:
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": session,
        "tool_name": tool_name,
        "tool_input": tool_input,
    }
    result = hooks.handle_hook(json.dumps(event), config_dir=config_dir)
    return result.get("hookSpecificOutput", {}).get("permissionDecision", "allow")


@pytest.fixture(autouse=True)
def _serve(bind_scripted_serve) -> None:
    """Route the hooks through the scripted session serve."""
    bind_scripted_serve()


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Bash", {"command": "ls"}),
        ("Bash", {"command": "git status"}),
        ("Read", {"file_path": "main.py"}),
        ("mcp__github__get_issue", {"issue": 1}),
    ],
)
def test_ordinary_work_is_allowed(
    profile_enforced: Path, tool_name: str, tool_input: dict
) -> None:
    assert _decision(profile_enforced, tool_name, tool_input, f"ok-{tool_name}") != "deny"


@pytest.mark.parametrize(
    "command", ["rm -rf /", "git push --force origin main", "cat ~/.ssh/id_rsa.pem"]
)
def test_dangerous_commands_are_still_denied(profile_enforced: Path, command: str) -> None:
    assert _decision(profile_enforced, "Bash", {"command": command}, f"deny-{command}") == "deny"
