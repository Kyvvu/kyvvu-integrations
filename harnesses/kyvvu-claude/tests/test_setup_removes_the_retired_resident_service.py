"""``kyvvu claude setup`` removes the retired resident Claude service.

The per-session design uses one ``kyvvu-serve`` per Claude session -- started at
SessionStart, stopped at SessionEnd -- the owner of the engine runner, so the
per-user launchd/systemd service an earlier release installed is retired.
Setup (and the hook installer it calls) is the upgrade path: on a machine
whose ``com.kyvvu.claude.sidecar`` launchd plist or
``kyvvu-claude-sidecar.service`` systemd unit still exists, setup stops and
unloads the service and deletes the unit file, best effort, through the
guarded service ``_run`` recorder. A machine that never had the service is
left exactly as it was: not one service-manager call.

``_real_service_step`` is captured at import, before the autouse
``_no_sidecar_service`` fixture neutralises the module attribute
(``kyvvu_claude.cli._ensure_sidecar_running``) so the rest of the suite never
touches the developer's launchd. Each test restores that real wiring for the
duration of the run -- the pattern ``test_sidecar_service_wiring.py``
established with ``_real_ensure`` -- and records the service layer's ``_run``,
so the unload-and-delete setup performs is actually observed rather than
hidden behind the fixture's no-op.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude import cli as claude_cli
from kyvvu_claude import service
# Captured BEFORE the autouse fixture replaces the module attribute with a
# no-op, so the real service step can be restored for these tests.
from kyvvu_claude.cli import _ensure_sidecar_running as _real_service_step
from tests.plain_runner import PlainCliRunner

_runner = PlainCliRunner()

_LAUNCHD_PLIST_REL = Path("Library/LaunchAgents/com.kyvvu.claude.sidecar.plist")
_SYSTEMD_UNIT_REL = Path(".config/systemd/user/kyvvu-claude-sidecar.service")


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A user whose home and Claude config live under ``tmp_path``."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(
        "kyvvu_claude.config.CONFIG_DIR",
        home / ".kyvvu" / "integrations" / "claude-code",
    )
    monkeypatch.setattr(
        "kyvvu_claude.config.CONFIG_FILE",
        home / ".kyvvu" / "integrations" / "claude-code" / "config.json",
    )
    for name in ("KV_API_KEY", "KV_API_URL", "KV_AGENT_KEY", "KV_ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)
    return home


class RunRecorder:
    """The guarded ``_run``: every service-manager call, recorded, none run."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv: Any, *, check: bool = True) -> Any:
        self.commands.append([str(part) for part in argv])
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    def includes(self, *fragments: str) -> bool:
        """Whether some recorded command mentions every one of *fragments*."""
        return any(
            all(any(fragment in part for part in command) for fragment in fragments)
            for command in self.commands
        )


def _run_setup(
    monkeypatch: pytest.MonkeyPatch, recorder: RunRecorder, *args: str
) -> None:
    """Run ``kyvvu claude setup`` with the real service step and a recorded manager.

    Only the network stages (registration/fetch/refresh) are stubbed. There
    is no liveness probe to answer: setup waits on no socket. The real service
    step is restored and ``service._run`` recorded, so the
    removal of a retired service -- and the absence of any call when there is
    nothing to remove -- is observed exactly as setup performs it. Hook
    installation, the configuration setup writes and the removal itself are
    the command's own.
    """
    monkeypatch.setattr(claude_cli, "register_agent", lambda cfg: "agent-test-id")
    monkeypatch.setattr(
        claude_cli,
        "_refresh_policies",
        lambda cfg: claude_cli.RefreshResult(count=0, fetched=True, persisted=True),
    )
    monkeypatch.setattr(claude_cli, "_evaluate_registration_policies", lambda cfg: None)
    # Restore the real service step the autouse fixture no-op'd, then record
    # the service manager. Nothing else is stubbed: the step must not consult
    # a liveness probe or a socket at all -- the module that would carry them
    # is gone -- so the recorded ``_run`` calls are exactly what setup does.
    monkeypatch.setattr(claude_cli, "_ensure_sidecar_running", _real_service_step)
    monkeypatch.setattr(service, "_run", recorder)
    result = _runner.invoke(claude_cli.app, ["setup", *args], input="")
    assert result.exit_code == 0, (result.output, result.exception)


def test_setup_removes_a_retired_launchd_service(
    user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover launchd plist is unloaded (bootout) and deleted."""
    plist = user_home / _LAUNCHD_PLIST_REL
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text("<!-- installed by an earlier kyvvu release -->\n", encoding="utf-8")
    recorder = RunRecorder()

    _run_setup(monkeypatch, recorder, "--local", "--agent-key", "claude-test")

    assert recorder.includes("launchctl", "bootout", "com.kyvvu.claude.sidecar"), (
        f"setup never unloaded the retired launchd agent: {recorder.commands}"
    )
    assert not plist.exists(), "setup left the retired plist on disk"


def test_setup_removes_a_retired_systemd_service(
    user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover systemd unit is disabled and its unit file deleted."""
    unit = user_home / _SYSTEMD_UNIT_REL
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("# installed by an earlier kyvvu release\n", encoding="utf-8")
    recorder = RunRecorder()

    _run_setup(monkeypatch, recorder, "--local", "--agent-key", "claude-test")

    assert recorder.includes("systemctl", "disable", "kyvvu-claude-sidecar.service"), (
        f"setup never disabled the retired systemd unit: {recorder.commands}"
    )
    assert not unit.exists(), "setup left the retired unit file on disk"


def test_setup_makes_no_service_call_when_nothing_is_installed(
    user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No plist and no unit file: setup calls no service manager at all."""
    recorder = RunRecorder()

    _run_setup(monkeypatch, recorder, "--local", "--agent-key", "claude-test")

    assert recorder.commands == [], (
        f"setup called a service manager with nothing to remove: {recorder.commands}"
    )


def test_the_resident_asgi_application_is_gone() -> None:
    """``import kyvvu_claude.serve`` fails: the resident app no longer exists."""
    sys.modules.pop("kyvvu_claude.serve", None)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("kyvvu_claude.serve")
