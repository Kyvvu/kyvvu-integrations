"""Claude Code maps commands and model calls to bare AAG properties."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks, session as session_mod
from kyvvu_claude.mapper import make_llm_call_behavior, map_tool_to_behavior
from kyvvu_engine import PolicyEngine
from kyvvu_engine.schemas import Action, ActionKind, Behavior, EvalContext


ROOT = Path(__file__).resolve().parents[3]
# The 2.0.0 safety manifest ships inside this package (#857).
MANIFESTS = [
    ROOT / "agents/kyvvu-claude/kyvvu_claude/manifests/claude-code-safety.yaml",
]


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "command"),
    [
        ("Bash", {"command": "git status"}, "git status"),
        ("Skill", {"skill_name": "review"}, "review"),
    ],
)
def test_execution_behaviors_expose_bare_command(
    tool_name: str, tool_input: dict[str, str], command: str,
) -> None:
    step = map_tool_to_behavior(tool_name, tool_input, "task", 1)
    assert step.kind == ActionKind.step_exec
    assert step.properties["command"] == command
    assert "exec" not in step.properties


def test_pre_tool_use_evaluates_bare_command(
    tmp_config_dir: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    config_mod.save(config_mod.Config(
        api_url="http://localhost:8000", api_key="KvKey-test",
        agent_id="claude-command-agent", enforce=True,
        environment="development", risk_classification="limited",
        log_location="none", incident_location="none",
    ), config_dir=tmp_config_dir)
    (tmp_config_dir / "policy_cache.json").write_text(json.dumps({
        "fetched_at": "2099-01-01T00:00:00Z",
        "etag": "",
        "api_url": "http://localhost:8000",
        "policies": [{
            "id": 1,
            "name": "permit-echo-command",
            "enforcement_point": "step_execution",
            "rule_type": "field_in_list",
            "params": {"field": "properties.command", "values": ["echo hello"]},
            "severity": "critical",
            "enabled": True,
        }],
    }), encoding="utf-8")
    session_mod.create_session("bare-command-session", config_dir=tmp_config_dir)

    decision = hooks.handle_pre_tool_use({
        "hook_event_name": "PreToolUse",
        "session_id": "bare-command-session",
        "tool_name": "Bash",
        "tool_input": {"command": "echo hello"},
    }, config_dir=tmp_config_dir)

    assert len(serve.evaluated) == 1
    evaluated = serve.evaluated[0]
    assert evaluated["kind"] == ActionKind.step_exec.value
    assert evaluated["properties"]["command"] == "echo hello"
    assert "exec" not in evaluated["properties"]
    assert decision == {}


def test_transcript_model_behavior_exposes_string_model_and_provider() -> None:
    step = make_llm_call_behavior({"model": "claude-sonnet-4-6"}, "task", 1)
    assert step.kind == ActionKind.step_model
    assert step.properties["model"] == "claude-sonnet-4-6"
    assert step.properties["provider"] == "anthropic"


@pytest.mark.parametrize("manifest_path", MANIFESTS, ids=["kyvvu-claude-bundled"])
def test_safety_manifest_blocks_force_push_using_bare_command(manifest_path: Path) -> None:
    manifest = yaml.safe_load(manifest_path.read_text())
    engine = PolicyEngine()
    engine.load_policies([
        {**policy, "id": index, "enabled": True}
        for index, policy in enumerate(manifest["policies"], start=1)
    ])
    step = Behavior(
        agent_id="agent", task_id="task", seq=1,
        kind=ActionKind.step_exec, step_name="Bash",
        properties={"command": "git push --force origin main"},
    )
    result = engine.evaluate(step, EvalContext(
        agent_id="agent", environment="development", risk_classification="limited",
        project_root=str(Path.home()),
    ))
    assert result.action == Action.block


@pytest.mark.parametrize("manifest_path", MANIFESTS, ids=["kyvvu-claude-bundled"])
def test_safety_manifest_uses_bare_command_paths(manifest_path: Path) -> None:
    manifest = yaml.safe_load(manifest_path.read_text())

    def fields(node):  # type: ignore[no-untyped-def]
        if isinstance(node, dict):
            if isinstance(node.get("field"), str):
                yield node["field"]
            for value in node.values():
                yield from fields(value)
        elif isinstance(node, list):
            for value in node:
                yield from fields(value)

    paths = list(fields(manifest["policies"]))
    assert paths.count("properties.command") == 19
    assert "properties.exec.command" not in paths
    assert manifest["version"] != "1.0.4"
