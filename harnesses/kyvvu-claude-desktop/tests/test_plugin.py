"""The plugin files, the API key and the packaged hook with a real Kyvvu process."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuSettings
from typer.testing import CliRunner

from kyvvu_claude_desktop import plugin_source_path, serve_events
from kyvvu_claude_desktop.__version__ import __version__
from kyvvu_claude_desktop.cli import app
from kyvvu_claude_desktop.config import Config, load, save
from kyvvu_claude_desktop.serve_process import add_undelivered, serve_command, undelivered
from kyvvu_claude_desktop.sessions import HANDLERS

HOOK = plugin_source_path() / "hooks" / "hook.py"


def hook(directory: Path, event: dict[str, Any], script: Path = HOOK, **environment: str) -> dict[str, Any]:
    env = {**os.environ, "KYVVU_CLAUDE_DESKTOP_DIR": str(directory), "CLAUDE_CODE_ENTRYPOINT": "remote_cowork"}
    done = subprocess.run([sys.executable, str(script)], input=json.dumps(event), text=True, capture_output=True,
                          env={**env, **environment}, check=True)
    return dict(json.loads(done.stdout))


def test_the_plugin_registers_exactly_the_handled_events() -> None:
    hooks = json.loads((plugin_source_path() / "hooks" / "hooks.json").read_text())["hooks"]
    assert set(hooks) == set(HANDLERS)


def test_versions_agree() -> None:
    assert json.loads((plugin_source_path() / ".claude-plugin" / "plugin.json").read_text())["version"] == __version__


def build_with(tmp_path: Path, *arguments: str, key: str = "") -> Path:
    wheel = tmp_path / "a-1-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    output = tmp_path / "kyvvu.zip"
    result = CliRunner().invoke(app, ["plugin", "--wheel", str(wheel), "--output", str(output), *arguments],
                                env={"KV_API_KEY": key})
    assert result.exit_code == 0, result.output
    assert "KvKey" not in result.output
    return output


def test_a_local_plugin_holds_no_key_and_no_bin_folder(tmp_path: Path) -> None:
    names = zipfile.ZipFile(build_with(tmp_path, "--local", key="KvKey-example")).namelist()
    assert sorted(names) == ["kyvvu/.claude-plugin/plugin.json", "kyvvu/hooks/hook.py", "kyvvu/hooks/hooks.json",
                             "kyvvu/wheels/a-1-py3-none-any.whl"]


def test_the_plugin_is_private_and_configures_a_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = build_with(tmp_path, "--api-url", "https://example.test", key="KvKey-example")
    assert output.stat().st_mode & 0o777 == 0o600
    zipfile.ZipFile(output).extractall(tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_DESKTOP_DIR", str(tmp_path / "home"))
    monkeypatch.setattr("kyvvu_claude_desktop.agent.register_agent", lambda config: "agent-1")
    arguments = ["setup", "--key-file", str(tmp_path / "kyvvu" / "kyvvu-key.json")]
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code == 0, result.output
    assert "KvKey" not in result.output
    config = load()
    assert (config.api_key, config.api_url, config.agent_key, config.agent_id) == (
        "KvKey-example", "https://example.test", "claude-desktop", "agent-1")
    assert "nothing changed" in CliRunner().invoke(app, arguments).output


def test_a_failed_start_is_shown_and_never_stops_claude(tmp_path: Path) -> None:
    shown = hook(tmp_path, {"hook_event_name": "SessionStart", "session_id": "s"})
    assert "this conversation is not logged: the plugin has no wheels" in shown["systemMessage"]
    assert hook(tmp_path, {"hook_event_name": "PreToolUse", "session_id": "s", "tool_name": "Bash"}) == {}
    assert "PreToolUse: kyvvu-claude-desktop is not set up" in (tmp_path / "hook.log").read_text()


def test_claude_code_in_a_terminal_is_left_alone(tmp_path: Path) -> None:
    directory = tmp_path / "home"
    assert hook(directory, {"hook_event_name": "SessionStart", "session_id": "s"}, CLAUDE_CODE_ENTRYPOINT="cli") == {}
    assert not directory.exists()


@pytest.mark.parametrize("fail_mode", ["open", "closed"])
def test_fail_mode_decides_when_there_is_no_answer(tmp_path: Path, fail_mode: str) -> None:
    save(Config(fail_mode=fail_mode), tmp_path)
    call = {"hook_event_name": "PreToolUse", "session_id": "s", "tool_name": "Bash"}
    answer = hook(tmp_path, call)
    assert answer == {} if fail_mode == "open" else answer["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert hook(tmp_path, {**call, "hook_event_name": "PostToolUse"}) == {}


@pytest.mark.parametrize("fail_mode", ["open", "closed"])
def test_the_engine_gets_the_same_fail_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_mode: str) -> None:
    _, environment = serve_command(Config(fail_mode=fail_mode), tmp_path)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert KyvvuSettings().fail_mode == fail_mode


@pytest.mark.parametrize(("failed", "lost"), [(0, 0), (1, 1)])
def test_the_end_of_a_turn_waits_for_delivery_and_counts_what_is_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed: int, lost: int,
) -> None:
    monkeypatch.setenv("KYVVU_CLAUDE_DESKTOP_DIR", str(tmp_path))
    runner = MagicMock()
    runner.report_status.return_value = SimpleNamespace(failed=failed, dropped=0)
    app = FastAPI()
    app.state.kyvvu_runner = runner
    serve_events.install(app)
    client = TestClient(app)
    client.post(serve_events.EVENT_PATH, json={"hook_event_name": "SessionStart", "session_id": "s"})
    runner.flush.assert_not_called()
    for _ in range(2):  # the same loss is counted once
        assert client.post(serve_events.EVENT_PATH, json={"hook_event_name": "Stop", "session_id": "s"}).json() == {}
    assert runner.flush.call_count == 2
    assert undelivered(tmp_path) == lost


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The packaged hook, imported to test its parts."""
    monkeypatch.setenv("KYVVU_CLAUDE_DESKTOP_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("packaged_hook", HOOK)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def test_a_process_with_an_old_proxy_is_replaced(tmp_path: Path, module: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[bool] = []
    monkeypatch.setattr(module, "alive", lambda: not stopped)
    monkeypatch.setattr(module, "stop", lambda: stopped.append(True))
    monkeypatch.setattr(module.subprocess, "Popen", MagicMock(side_effect=OSError("started again")))
    (tmp_path / "run").mkdir()
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    (tmp_path / "run" / "network").write_text(module.network())
    module.start()
    assert not stopped
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:2")
    with pytest.raises(OSError, match="started again"):
        module.start()
    assert stopped


def test_a_loss_is_shown_once(tmp_path: Path, module: Any) -> None:
    assert module.lost() == ""
    add_undelivered(tmp_path, 1)
    assert module.lost().startswith("1 report(s)")
    assert module.lost() == ""
    add_undelivered(tmp_path, 1)
    assert module.lost().startswith("2 report(s)")
