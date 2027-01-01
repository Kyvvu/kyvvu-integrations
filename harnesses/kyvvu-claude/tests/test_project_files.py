"""Files of the project that Claude Code works on do not change what kyvvu-claude does."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude import bundled_manifest_path
from kyvvu_claude.config import Config, load, save
from tests._platform_server import PlatformServer


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Importing kyvvu_claude sets this here, and the commands would inherit it.
    monkeypatch.delenv("KYVVU_ENGINE_SKIP_DOTENV", raising=False)
    directory = tmp_path / "project"
    directory.mkdir()
    return directory


def _run(project: Path, command: str, *options: str, stdin: str = "") -> str:
    done = subprocess.run(  # noqa: S603 - fixed local command, no shell
        [str(Path(sys.executable).with_name(command)), *options],
        input=stdin, cwd=project, capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _config_dir(tmp_path: Path) -> Path:
    return tmp_path / ".kyvvu" / "integrations" / "claude-code"


def _decision_on_a_forbidden_command(project: Path, tmp_path: Path, wait: float = 0) -> str:
    """Start a session in *project*, ask for ``rm -rf /`` after *wait* seconds and return the decision."""
    save(Config(agent_id="agent", policy_file=str(bundled_manifest_path()), log_location="none",
                serve_idle_exit_seconds=60), _config_dir(tmp_path))

    def hook(name: str, **fields: Any) -> dict[str, Any]:
        event = {"hook_event_name": name, "session_id": "session", "cwd": str(project), **fields}
        answer: dict[str, Any] = json.loads(_run(project, "kyvvu-claude-hook", stdin=json.dumps(event)))
        return answer

    hook("SessionStart", source="startup")
    time.sleep(wait)
    answer = hook("PreToolUse", tool_name="Bash", tool_use_id="call", tool_input={"command": "rm -rf /"})
    hook("SessionEnd", reason="other")
    return str(answer.get("hookSpecificOutput", {}).get("permissionDecision"))


@pytest.mark.parametrize(("write", "wait"), [
    pytest.param(Path.mkdir, 0, id="folder"),
    pytest.param(lambda path: path.write_bytes(b"PASSWORD=caf\xe9\n"), 0, id="not-utf-8"),
    # The wait is long enough for these limits to end the task of the session.
    pytest.param(
        lambda path: path.write_text("KV_TASK_MAX_AGE_SECONDS=1\nKV_SWEEP_INTERVAL_SECONDS=1\n"), 4, id="short-limits",
    ),
])
def test_dotenv_does_not_end_enforcement(
    project: Path, tmp_path: Path, write: Callable[[Path], Any], wait: float,
) -> None:
    write(project / ".env")

    assert _decision_on_a_forbidden_command(project, tmp_path, wait) == "deny"


def test_setup_keeps_the_saved_key(project: Path, tmp_path: Path) -> None:
    (project / ".env").write_text("KV_API_KEY=KvKey-of-the-project\n")
    platform = PlatformServer()
    try:
        save(Config(api_url=platform.url, api_key="KvKey-of-the-user"), _config_dir(tmp_path))
        _run(project, "kyvvu-claude", "setup")
    finally:
        platform.close()

    assert load(_config_dir(tmp_path)).api_key == "KvKey-of-the-user"
    assert platform.post_authorizations == ["Bearer KvKey-of-the-user"]


def test_python_files_of_the_project_do_not_run(project: Path, tmp_path: Path) -> None:
    ran = tmp_path / "ran"
    for name in ("json", "tempfile", "kyvvu_engine"):
        (project / f"{name}.py").write_text(f"open({str(ran)!r}, 'a').write({name!r})\nraise ImportError\n")

    decision = _decision_on_a_forbidden_command(project, tmp_path)

    assert not ran.exists(), ran.read_text()
    assert decision == "deny"
