"""Shipped policies read tool and model data from the step fields that carry it."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

from kyvvu_claude.mapper import make_llm_call_behavior, map_tool_to_behavior
from kyvvu_engine import Action, EvalContext, PolicyEngine


ROOT = Path(__file__).resolve().parents[3]
MANIFEST_DIRS = (
    ROOT / "agents/kyvvu-claude" / "kyvvu_claude" / "manifests",
)
RETIRED_PROPERTIES = ("tool_input", "proposed_tools")
# The 2.0.0 safety manifest ships inside this package (#857), not in the
# public catalogue or the API library.
CLAUDE_SAFETY_MANIFESTS = (
    ROOT / "agents/kyvvu-claude" / "kyvvu_claude" / "manifests" / "claude-code-safety.yaml",
)


def _property_path_is_retired(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    path = value.removeprefix("properties.")
    return any(path == name or path.startswith(f"{name}.") for name in RETIRED_PROPERTIES)


def _assert_property_param_uses_current_paths(value: Any, manifest_path: Path) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert not _property_path_is_retired(key), (manifest_path, key)
            _assert_property_param_uses_current_paths(item, manifest_path)
    elif isinstance(value, list):
        for item in value:
            _assert_property_param_uses_current_paths(item, manifest_path)
    else:
        assert not _property_path_is_retired(value), (manifest_path, value)


def _check_policy_paths(node: Any, manifest_path: Path) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "field" and isinstance(value, str):
                assert not any(
                    value == f"properties.{name}" or value.startswith(f"properties.{name}.")
                    for name in RETIRED_PROPERTIES
                ), (manifest_path, value)
            if key.startswith("property_") or key.endswith("_property_filter"):
                _assert_property_param_uses_current_paths(value, manifest_path)
            _check_policy_paths(value, manifest_path)
    elif isinstance(node, list):
        for item in node:
            _check_policy_paths(item, manifest_path)


def test_shipped_manifest_policy_paths_match_tool_and_model_step_data() -> None:
    loaded: list[Path] = []
    for directory in MANIFEST_DIRS:
        paths = sorted(directory.rglob("*.yaml"))
        assert paths, directory
        for path in paths:
            manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
            assert isinstance(manifest, dict) and isinstance(manifest.get("policies"), list), path
            _check_policy_paths(manifest["policies"], path)
            loaded.append(path)
    assert loaded

    tool = map_tool_to_behavior("Write", {"content": "private"}, "task", 1)
    model = make_llm_call_behavior({"tool_names": ["Read"]}, "task", 2)
    assert tool.input == {"content": "private"}
    assert "tool_input" not in tool.properties
    assert model.output is not None and model.output["proposed_tools"] == ["Read"]
    assert "proposed_tools" not in model.properties


def _rewrite_command_field(node: Any, new_field: str) -> None:
    """Point every ``properties.command`` field in *node* at *new_field*."""
    if isinstance(node, dict):
        if node.get("field") == "properties.command":
            node["field"] = new_field
        for value in node.values():
            _rewrite_command_field(value, new_field)
    elif isinstance(node, list):
        for value in node:
            _rewrite_command_field(value, new_field)


def test_shipped_force_push_policy_reads_mapped_tool_arguments() -> None:
    command = "git push --force origin main"
    step = map_tool_to_behavior("Bash", {"command": command}, "task", 1, agent_id="agent")
    safe_step = map_tool_to_behavior("Bash", {"command": "git status"}, "safe-task", 1, agent_id="agent")
    assert step.input == {"command": command}

    for path in CLAUDE_SAFETY_MANIFESTS:
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        policy = next(
            item for item in manifest["policies"]
            if item["name"] == "No force push to main or master"
        )
        context = EvalContext(
            agent_id="agent", environment="development", risk_classification="limited",
            project_root=str(ROOT),
        )

        # Exercise the shipped rule against the mapped tool step, then verify
        # its command predicate also resolves the raw input field directly.
        for candidate in (policy, deepcopy(policy)):
            if candidate is not policy:
                _rewrite_command_field(candidate, "input.command")
            engine = PolicyEngine()
            engine.load_policies([{**candidate, "id": 1, "enabled": True}])
            assert engine.evaluate(step, context).action == Action.block, path
            assert engine.evaluate(safe_step, context).action == Action.allow, path

    assert "tool_input" not in step.properties
