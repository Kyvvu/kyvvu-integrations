"""The shipped Claude Code safety manifest protects its own enforcement state."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kyvvu_claude.mapper import map_tool_to_behavior
from kyvvu_engine import PolicyEngine
from kyvvu_engine.schemas import Action, EvalContext


ROOT = Path(__file__).resolve().parents[3]
# Load the integration-owned example that `setup --local` enforces.
MANIFESTS = [
    ROOT / "harnesses/kyvvu-claude/kyvvu_claude/manifests/claude-code-safety.yaml",
]


@pytest.fixture(params=MANIFESTS, ids=["kyvvu-claude-bundled"])
def safety_engine(request: pytest.FixtureRequest) -> PolicyEngine:
    manifest = yaml.safe_load(request.param.read_text())
    engine = PolicyEngine()
    engine.load_policies([
        {**policy, "id": index, "enabled": True}
        for index, policy in enumerate(manifest["policies"], start=1)
    ])
    return engine


def _evaluate_tool(
    engine: PolicyEngine, tool_name: str, tool_input: dict[str, str]
) -> Action:
    behavior = map_tool_to_behavior(
        tool_name, tool_input, task_id="enforcement-state-test", seq=1, agent_id="test"
    )
    context = EvalContext(
        agent_id="test",
        environment="development",
        risk_classification="limited",
        project_root=str(Path.home()),
    )
    return engine.evaluate(behavior, context).action


class TestClaudeCodeEnforcementStateProtection:
    @pytest.mark.parametrize("command", [
        "kyvvu-claude hook",
        "printf '%s' '{\"hook_event_name\":\"SessionEnd\"}' | kyvvu-claude hook",
        "kyvvu-claude hook < ./event.json",
        "kyvvu-claude init",
        "kyvvu-claude status",
        "kyvvu-claude uninstall-hooks",
    ])
    def test_bash_cannot_invoke_kyvvu_claude(
        self, safety_engine: PolicyEngine, command: str
    ) -> None:
        assert _evaluate_tool(safety_engine, "Bash", {"command": command}) == Action.block

    @pytest.mark.parametrize("tool_name", ["Write", "Edit"])
    @pytest.mark.parametrize("relative_path", [
        # 2.0.0 protects Claude Code's settings file and kyvvu-claude's
        # integration state directory by target.host; a file-tool write to
        # either is denied by "No change to Kyvvu or Claude Code settings".
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".kyvvu/integrations/claude-code/config.json",
        ".kyvvu/integrations/claude-code/sessions/forged.json",
    ])
    def test_file_tools_cannot_change_enforcement_state(
        self, safety_engine: PolicyEngine, tool_name: str, relative_path: str
    ) -> None:
        path = Path.home() / relative_path
        tool_input = {"file_path": str(path), "content": "{}"}
        if tool_name == "Edit":
            tool_input = {"file_path": str(path), "old_string": "a", "new_string": "b"}
        assert _evaluate_tool(safety_engine, tool_name, tool_input) == Action.block

    @pytest.mark.parametrize("path", [
        "~/.kyvvu-claude/config.json",
        "~/.kyvvu-claude/policy_cache.json",
        "~/.kyvvu-claude/sessions/forged.json",
        "~/.kyvvu-claude/other/nested-state.json",
        str(Path.home() / ".kyvvu-claude" / "sessions" / "forged.json"),
    ])
    def test_bash_cannot_write_enforcement_state(
        self, safety_engine: PolicyEngine, path: str
    ) -> None:
        command = f"printf '%s' '{{}}' > {path}"
        assert _evaluate_tool(safety_engine, "Bash", {"command": command}) == Action.block

    @pytest.mark.parametrize("command", [
        "cat ~/.kyvvu-claude/config.json",
        "ls ~/.kyvvu-claude/",
    ])
    def test_bash_cannot_read_enforcement_state(
        self, safety_engine: PolicyEngine, command: str
    ) -> None:
        assert _evaluate_tool(safety_engine, "Bash", {"command": command}) == Action.block

    @pytest.mark.parametrize("command", ["ls", "printf '%s' '{}' > ./out.json"])
    def test_ordinary_bash_commands_are_allowed(
        self, safety_engine: PolicyEngine, command: str
    ) -> None:
        assert _evaluate_tool(safety_engine, "Bash", {"command": command}) == Action.allow

    def test_write_to_project_file_is_allowed(self, safety_engine: PolicyEngine) -> None:
        path = Path.home() / "project" / "main.py"
        assert _evaluate_tool(safety_engine, "Write", {
            "file_path": str(path), "content": "print('hello')",
        }) == Action.allow

    def test_read_from_project_file_is_allowed(self, safety_engine: PolicyEngine) -> None:
        path = Path.home() / "project" / "main.py"
        assert _evaluate_tool(safety_engine, "Read", {
            "file_path": str(path),
        }) == Action.allow
