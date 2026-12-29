"""The README says what Kyvvu does: its YAML examples and its claims about approvals run here."""
from __future__ import annotations

import re
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from kyvvu_engine import load_manifest_policies

from tests.support import Recording, tool_call

README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
MANIFESTS = Path(str(files("kyvvu_hermes"))) / "manifests"


def readme_yaml(name: str) -> str:
    """The YAML block of the README whose ``name`` is this."""
    blocks = re.findall(r"```yaml\n(.*?)```", README, re.S)
    return next(block for block in blocks if yaml.safe_load(block)["name"] == name)


def policies(path: Path) -> list[dict[str, Any]]:
    return list(load_manifest_policies(str(path)))


def ask(recording: Recording, tool: str, args: dict[str, Any], call_id: str, answer: str) -> bool:
    """Whether Hermes is told to ask about this call; the user then gives this answer."""
    call = tool_call(tool, args, call_id)
    decision = recording.send("pre_tool_call", **call)
    if decision["decision"] == "approve":
        recording.send("post_approval_response", session_id=call["session_id"],
                       pattern_key=f"plugin_rule:{decision['rule_key']}", choice=answer)
    recording.send("post_tool_call", **call, status="ok", result="{}")
    return bool(decision["decision"] == "approve")


@pytest.mark.parametrize(("manifest", "asked"), [("example.yaml", [True, False, False]), ("bind", [True, True, False])])
@pytest.mark.parametrize("answer", ["once", "session"])
def test_what_an_approval_covers(manifest: str, asked: list[bool], answer: str, tmp_path: Path) -> None:
    path = MANIFESTS / manifest
    if manifest == "bind":
        path = tmp_path / "bind.yaml"
        path.write_text(readme_yaml("My approvals"))
    recording = Recording(policies(path))
    try:
        assert [
            ask(recording, "terminal", {"command": "ls"}, "c1", answer),
            ask(recording, "terminal", {"command": "rm -r build"}, "c2", answer),
            ask(recording, "mcp__crm__delete_customer", {"id": "1"}, "c3", answer),
        ] == asked
    finally:
        recording.close()


def test_hermes_safety_only_blocks_and_warns() -> None:
    assert not [policy for policy in policies(MANIFESTS / "hermes-safety.yaml")
                if policy["rule_type"] == "step_requires_gate"]
    for answer, asked in (("once", [True, True]), ("session", [True, False])):
        recording = Recording(policies(MANIFESTS / "hermes-safety.yaml"))
        try:
            sudo = {"command": "sudo ls"}
            assert [ask(recording, "terminal", sudo, call_id, answer) for call_id in ("c1", "c2")] == asked
        finally:
            recording.close()


def test_the_example_policy_for_an_mcp_tool(tmp_path: Path) -> None:
    path = tmp_path / "mine.yaml"
    path.write_text(readme_yaml("My policies"))
    recording = Recording(policies(path))
    try:
        for tool, decision in (("mcp__github__create_issue", "block"), ("mcp__github__list_issues", "allow")):
            assert recording.send("pre_tool_call", **tool_call(tool, {}, tool))["decision"] == decision
    finally:
        recording.close()


@pytest.mark.parametrize("labelled", [True, False])
def test_a_label_for_personal_data(labelled: bool, tmp_path: Path) -> None:
    template = tmp_path / "my-hermes.template.yaml"
    template.write_text(readme_yaml("my-hermes"))
    recording = Recording(policies(MANIFESTS / "example.yaml"), template_file=str(template) if labelled else "")
    send = "mcp__mail__send_message"
    try:
        assert not ask(recording, send, {"to": "a"}, "c1", "deny")
        assert not ask(recording, "mcp__crm__get_customer", {"id": "1"}, "c2", "deny")
        after = recording.send("pre_tool_call", **tool_call(send, {"to": "a"}, "c3"))
        assert after["decision"] == ("block" if labelled else "allow")
        assert ("No sending or creating after reading personal data" in after["message"]) == labelled
        assert recording.evaluated[0].kind.value == recording.evaluated[-1].kind.value == "step.resource"
    finally:
        recording.close()


def test_the_limit_on_model_calls_warns_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    recording = Recording(policies(MANIFESTS / "example.yaml"))
    try:
        for _ in range(27):
            assert recording.send("post_api_request", session_id="contract-session", model="m")["decision"] == "allow"
        warnings = [line for line in caplog.messages if "At most 25 model calls per task" in line]
        assert warnings == ["warn   llm_call  (At most 25 model calls per task)"] * 2
        answer = recording.send("pre_tool_call", **tool_call("read_file", {"path": "a"}))
        assert answer == {"decision": "allow", "message": ""}
    finally:
        recording.close()
