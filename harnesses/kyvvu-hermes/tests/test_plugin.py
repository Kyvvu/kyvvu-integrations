"""The Hermes plugin forwards events and decides nothing by itself."""
from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from kyvvu_hermes import plugin_source_path
from kyvvu_hermes.__version__ import __version__


@pytest.fixture
def plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    spec = importlib.util.spec_from_file_location("kyvvu_plugin_under_test", plugin_source_path() / "__init__.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("KYVVU_HERMES_CONFIG_DIR", str(tmp_path))
    (tmp_path / "plugin").mkdir()
    (tmp_path / "plugin" / "serve.token").write_text("token\n")
    (tmp_path / "plugin" / "plugin.json").write_text(json.dumps({
        "serve_command": ["/bin/false"], "fail_mode": "closed", "enforce": True, "start_timeout_seconds": 1,
    }))
    return module


def answering(plugin: Any, monkeypatch: pytest.MonkeyPatch, answer: Any, status: int = 200) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(plugin, "ensure_sidecar", lambda cfg: None)

    def request(cfg: Any, method: str, path: str, body: Any, timeout: float) -> tuple[int, Any]:
        sent.append({"method": method, "path": path, "body": body})
        return status, answer

    monkeypatch.setattr(plugin, "_request", request)
    return sent


CALL = {"tool_name": "terminal", "args": {"command": "ls"}, "session_id": "s", "task_id": "t", "tool_call_id": "c",
        "turn_id": "u", "api_request_id": "r", "middleware_trace": [], "telemetry_schema_version": "v1"}


def test_plugin_uses_the_standard_library_only() -> None:
    tree = ast.parse((plugin_source_path() / "__init__.py").read_text())
    roots = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
             for alias in node.names}
    roots |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert roots - {"agent", "approval"} <= set(sys.stdlib_module_names)  # Hermes' own packages


def test_plugin_version_matches_the_package(plugin: Any) -> None:
    assert plugin.PLUGIN_VERSION == __version__
    assert f'version: "{__version__}"' in (plugin_source_path() / "plugin.yaml").read_text()


@pytest.mark.parametrize("event", ["pre_tool_call", "tool_execution", "post_tool_call", "post_api_request",
                                   "on_session_start", "on_session_finalize", "post_approval_response",
                                   "subagent_start", "subagent_stop", "post_compaction",
                                   "pre_llm_call", "post_llm_call", "on_steer_drained"])
def test_forwards_the_event_unchanged(plugin: Any, monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    sent = answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    kwargs = {**CALL, "result": "{}", "status": "ok", "model": "m", "platform": "cli", "reason": "shutdown",
              "usage": {"input_tokens": 1}, "conversation_history": [{"role": "user", "content": "private"}]}
    plugin.forward(event, kwargs)
    body = sent[0]["body"]
    assert sent[0]["path"] == "/hermes/event" and body["event"] == event
    assert body["data"] == {key: kwargs[key] for key in plugin.FIELDS[event] if key in kwargs}
    assert "conversation_history" not in json.dumps(body)
    assert ("approval" in body) == (event == "pre_tool_call")


def test_directives(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    assert plugin.on_pre_tool_call(**CALL) is None
    answering(plugin, monkeypatch, {"decision": "block", "message": "[kyvvu] no"})
    assert plugin.on_pre_tool_call(**CALL) == {"action": "block", "message": "[kyvvu] no"}
    answering(plugin, monkeypatch, {"decision": "approve", "message": "[kyvvu] ask", "rule_key": "kyvvu:r.c"})
    assert plugin.on_pre_tool_call(**CALL) == {"action": "approve", "message": "[kyvvu] ask", "rule_key": "kyvvu:r.c"}


def test_execution_middleware_runs_the_tool_only_when_allowed(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []

    def body(args: Any) -> str:
        ran.append(args)
        return "done"

    answering(plugin, monkeypatch, {"decision": "block", "message": "[kyvvu] no"})
    assert json.loads(plugin.tool_execution(next_call=body, **CALL)) == {"error": "[kyvvu] no"}
    assert ran == []
    answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    assert plugin.tool_execution(next_call=body, **CALL) == "done" and ran == [{"command": "ls"}]


def test_tool_errors_pass_through_the_middleware(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    answering(plugin, monkeypatch, {"decision": "allow", "message": ""})

    def body(args: Any) -> str:
        raise RuntimeError("tool failed")

    with pytest.raises(RuntimeError, match="tool failed"):
        plugin.tool_execution(next_call=body, **CALL)


@pytest.mark.parametrize(("mode", "blocked"), [("closed", True), ("open", False)])
def test_unreachable_sidecar_follows_fail_mode(plugin: Any, tmp_path: Path, mode: str, blocked: bool) -> None:
    settings = json.loads((tmp_path / "plugin" / "plugin.json").read_text())
    (tmp_path / "plugin" / "plugin.json").write_text(json.dumps({**settings, "fail_mode": mode}))
    directive = plugin.on_pre_tool_call(**CALL)
    assert (directive is not None) == blocked
    if blocked:
        assert directive["action"] == "block" and "fail_mode=closed (deny)" in directive["message"]


def test_external_sidecar_is_never_started(plugin: Any, tmp_path: Path) -> None:
    started = tmp_path / "started"
    settings = json.loads((tmp_path / "plugin" / "plugin.json").read_text())
    (tmp_path / "plugin" / "plugin.json").write_text(json.dumps({
        **settings, "external_sidecar": True, "serve_command": ["/usr/bin/touch", str(started)]}))
    assert "external sidecar does not answer" in plugin.on_pre_tool_call(**CALL)["message"]
    assert not started.exists()


def test_only_answers_to_kyvvu_requests_are_forwarded(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    plugin.on_post_approval_response(pattern_key="recursive delete", choice="once", command="rm -r x")
    plugin.on_post_approval_response(pattern_key="plugin_rule:kyvvu:r.c", choice="once", command="private")
    assert [item["body"]["data"] for item in sent] == [{"pattern_key": "plugin_rule:kyvvu:r.c", "choice": "once"}]


def test_compaction_in_place_is_not_forwarded(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    plugin.on_post_compaction(session_id="s", old_session_id="")
    assert sent == []


def test_missing_configuration_blocks(plugin: Any, tmp_path: Path) -> None:
    (tmp_path / "plugin" / "plugin.json").unlink()
    assert plugin.on_pre_tool_call(**CALL)["action"] == "block"


@pytest.mark.parametrize(("enforce", "blocked"), [(True, True), (False, False)])
def test_no_verdict_blocks_under_enforce(
    plugin: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enforce: bool, blocked: bool,
) -> None:
    settings = json.loads((tmp_path / "plugin" / "plugin.json").read_text())
    (tmp_path / "plugin" / "plugin.json").write_text(json.dumps({**settings, "enforce": enforce, "fail_mode": "open"}))
    answering(plugin, monkeypatch, {"detail": "error"}, status=500)
    assert (plugin.on_pre_tool_call(**CALL) is not None) == blocked


def test_observer_hooks_never_raise(plugin: Any) -> None:
    plugin.on_post_tool_call(**CALL, result="{}")
    plugin.on_session_start(session_id="s")


def test_long_results_are_bounded_for_transport(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    plugin.forward("post_tool_call", {**CALL, "result": "x" * (plugin.TEXT_LIMIT + 5)})
    data = sent[0]["body"]["data"]
    assert len(data["result"]) == plugin.TEXT_LIMIT and data["result_chars"] == plugin.TEXT_LIMIT + 5


def test_messages_are_sent_as_text(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    sent = answering(plugin, monkeypatch, {"decision": "allow", "message": ""})
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,private"}}
    history = [{"role": "user", "content": "private"}]
    plugin.on_pre_llm_call(session_id="s", user_message=[{"type": "text", "text": "What is this?"}, image],
                           conversation_history=history)
    plugin.on_post_llm_call(session_id="s", assistant_response="A cat.", user_message="private")
    plugin.on_post_llm_call(session_id="s", assistant_response="x" * (plugin.TEXT_LIMIT + 5))
    first, second, third = (item["body"]["data"] for item in sent)
    assert first == {"session_id": "s", "user_message": "What is this?\n[image_url]"}
    assert second == {"session_id": "s", "assistant_response": "A cat."}
    assert third["assistant_response_chars"] == plugin.TEXT_LIMIT + 5


def test_approval_is_unavailable_outside_hermes(plugin: Any) -> None:
    state = plugin.approval_state()
    assert state["available"] is False and state["unknown"] is True and "1.0.7" in state["reason"]
