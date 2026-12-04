"""The per-session ``kyvvu-serve`` as Claude Code sees it: through ``kyvvu-claude-hook``.

Claude Code runs one ``kyvvu-claude-hook`` process per hook event, with the
event JSON on stdin and the decision read from stdout. These tests do exactly
that -- real subprocesses of the installed console script, under a temporary
``HOME`` so the install's config dir (``~/.kyvvu/integrations/claude-code``)
and the per-user runtime dir the serve socket binds under are this test's own
-- and assert what a session observes:

- two SessionStart hooks for one session, delivered concurrently by two
  processes, leave exactly one live ``kyvvu-serve`` for that session;
- ``serve_idle_exit_seconds`` in ``config.json`` is the ``--idle-exit`` the
  spawned serve runs with, and with no such key it is 3600;
- when the serve cannot start (a policy file that does not parse), the
  session's PreToolUse denies under ``fail_mode: closed`` and allows -- no
  deny or ask decision -- under ``fail_mode: open``.

The spawned serve's argv is read from ``/proc``, so the serve-observing tests
are Linux-only. Every subprocess carries a timeout a little above the hook's
own budget, and the fixture kills every serve whose argv names this test's
temporary tree, so a missing behaviour fails the test instead of hanging or
leaking a server.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude import bundled_manifest_path, config as config_mod

pytestmark = [
    pytest.mark.skipif(
        not hasattr(os, "kill") or not hasattr(signal, "SIGTERM"),
        reason="a per-session serve process needs POSIX signals",
    ),
    pytest.mark.skipif(
        not Path("/proc").is_dir(),
        reason="reading a spawned serve's argv needs Linux /proc",
    ),
]

#: One hook may spend the serve's 5 s readiness budget (twice, when it yields
#: to a concurrent start that is refused); a hook still running well past that
#: is the failure, not something to wait on.
_HOOK_TIMEOUT_SECONDS = 45.0
_READINESS_SECONDS = 10.0
_SHUTDOWN_SECONDS = 5.0
_DEFAULT_IDLE_EXIT_SECONDS = 3600.0

_AGENT = "claude-code-testhost-tester"
_WORKSPACE = "/Users/dev/project"


def _hook_executable() -> str:
    """The installed ``kyvvu-claude-hook`` beside this interpreter, else on PATH."""
    beside = Path(sys.executable).with_name("kyvvu-claude-hook")
    if beside.exists():
        return str(beside)
    found = shutil.which("kyvvu-claude-hook")
    if found is None:  # pragma: no cover - the workspace sync installs it
        pytest.skip("the kyvvu-claude-hook console script is not installed")
    return found


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - alive, not ours
        return True
    return True


def _cmdline(pid: int) -> list[str]:
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _is_zombie(pid: int) -> bool:
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text(encoding="utf-8")
    except OSError:
        return True
    # The state follows the parenthesised command name.
    return stat.rsplit(")", 1)[-1].split()[0] == "Z"


@dataclass
class Install:
    """A ``kyvvu claude setup --local``-shaped install under a temporary HOME."""

    home: Path
    runtime_dir: Path

    @property
    def config_dir(self) -> Path:
        return self.home / ".kyvvu" / "integrations" / "claude-code"

    def write_config(self, **overrides: Any) -> None:
        """Write ``config.json`` the way setup does, then apply raw overrides.

        Overrides go into the JSON document directly, so a key the config
        file must accept (``serve_idle_exit_seconds``) is written exactly as
        a user editing the file would write it.
        """
        config_mod.save(
            config_mod.Config(
                api_url="",
                api_key="",
                agent_id=_AGENT,
                agent_key=_AGENT,
                enforce=True,
                fail_mode="closed",
                environment="development",
                log_location="none",
                policy_file=str(bundled_manifest_path()),
            ),
            self.config_dir,
        )
        config_file = self.config_dir / "config.json"
        document = json.loads(config_file.read_text(encoding="utf-8"))
        document.update(overrides)
        config_file.write_text(json.dumps(document), encoding="utf-8")

    def env(self) -> dict[str, str]:
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("KV_") and name != "KYVVU_CLAUDE_SERVICE"
        }
        env["HOME"] = str(self.home)
        env["XDG_RUNTIME_DIR"] = str(self.runtime_dir)
        return env

    def event(self, name: str, session_id: str, **fields: Any) -> dict[str, Any]:
        event: dict[str, Any] = {
            "hook_event_name": name,
            "session_id": session_id,
            "cwd": _WORKSPACE,
        }
        event.update(fields)
        return event

    def launch(self, event: dict[str, Any]) -> subprocess.Popen[str]:
        """Start one hook process for *event*, as Claude Code does."""
        # The event goes in as a file, not a pipe the test writes and closes:
        # on Python 3.11, communicate() flushes a stdin pipe the caller already
        # closed and raises "I/O operation on closed file".
        with tempfile.TemporaryFile("w+", encoding="utf-8") as event_file:
            event_file.write(json.dumps(event))
            event_file.seek(0)
            return subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                [_hook_executable()],
                stdin=event_file,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=self.env(),
                cwd=str(self.home),
            )

    @staticmethod
    def finish(process: subprocess.Popen[str]) -> dict[str, Any]:
        """Wait for one hook process and return the decision it printed."""
        try:
            stdout, stderr = process.communicate(timeout=_HOOK_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            pytest.fail(f"a hook process did not answer within {_HOOK_TIMEOUT_SECONDS:.0f}s")
        assert process.returncode == 0, (
            f"the hook process exited {process.returncode}: stdout={stdout!r} stderr={stderr!r}"
        )
        decision = json.loads(stdout or "{}")
        assert isinstance(decision, dict), f"the hook printed a non-object: {stdout!r}"
        return decision

    def hook(self, event: dict[str, Any]) -> dict[str, Any]:
        return self.finish(self.launch(event))

    def serve_pids(self) -> list[int]:
        """Every live ``kyvvu-serve`` whose argv names this install's tree.

        Read from the process table, not from the session's pid file: a second
        serve overwrites the pid file it shares with the first, so the file
        alone would only ever name one of them.
        """
        tree = str(self.home)
        pids: list[int] = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            argv = _cmdline(pid)
            if any("kyvvu-serve" in arg for arg in argv) and "--uds" in argv and any(tree in part for part in argv):
                if not _is_zombie(pid):
                    pids.append(pid)
        return sorted(pids)

    def wait_for_one_serve(self) -> int:
        """The one live serve of this install, waiting out its readiness."""
        deadline = time.monotonic() + _READINESS_SECONDS
        pids: list[int] = []
        while time.monotonic() < deadline:
            pids = self.serve_pids()
            if pids:
                return pids[0]
            time.sleep(0.05)
        pytest.fail(f"no kyvvu-serve was running {_READINESS_SECONDS:.0f}s after SessionStart")

    def reap(self) -> None:
        for pid in self.serve_pids():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
        deadline = time.monotonic() + _SHUTDOWN_SECONDS
        while time.monotonic() < deadline and self.serve_pids():
            time.sleep(0.05)
        for pid in self.serve_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


@pytest.fixture()
def install(tmp_path: Path) -> Iterator[Install]:
    home = tmp_path / "home"
    home.mkdir()
    runtime_dir = tmp_path / "run"
    runtime_dir.mkdir(mode=0o700)
    installed = Install(home=home, runtime_dir=runtime_dir)
    installed.write_config()
    try:
        yield installed
    finally:
        installed.reap()


def _idle_exit_of(argv: list[str]) -> float:
    assert "--idle-exit" in argv, f"the session's serve runs with no --idle-exit: {argv}"
    return float(argv[argv.index("--idle-exit") + 1])


class TestConcurrentSessionStartsShareOneServe:
    """Two SessionStart hook processes for one session start one serve."""

    def test_two_concurrent_session_start_hooks_leave_exactly_one_live_serve(
        self, install: Install
    ) -> None:
        session_id = "a1a1a1a1-a1a1-41a1-81a1-a1a1a1a1a1a1"
        event = install.event("SessionStart", session_id, source="startup")

        processes = [install.launch(event), install.launch(event)]
        results = [Install.finish(process) for process in processes]

        assert all("stopReason" not in result for result in results), (
            f"a concurrent SessionStart was refused: {results}"
        )
        install.wait_for_one_serve()
        # Let a slower second spawn finish binding before counting.
        time.sleep(1.0)
        pids = install.serve_pids()
        assert len(pids) == 1, (
            f"two concurrent SessionStart hooks for one session left {len(pids)} "
            f"live kyvvu-serve processes, not one: {[(pid, _cmdline(pid)) for pid in pids]}"
        )

    def test_three_concurrent_session_start_hooks_leave_exactly_one_live_serve(
        self, install: Install
    ) -> None:
        session_id = "b2b2b2b2-b2b2-42b2-82b2-b2b2b2b2b2b2"
        event = install.event("SessionStart", session_id, source="startup")

        processes = [install.launch(event) for _ in range(3)]
        results = [Install.finish(process) for process in processes]

        assert all("stopReason" not in result for result in results), (
            f"a concurrent SessionStart was refused: {results}"
        )
        install.wait_for_one_serve()
        time.sleep(1.0)
        pids = install.serve_pids()
        assert len(pids) == 1, (
            f"three concurrent SessionStart hooks for one session left {len(pids)} "
            f"live kyvvu-serve processes, not one"
        )


class TestTheServeIdleExitIsConfigurable:
    """``serve_idle_exit_seconds`` in config.json is the serve's ``--idle-exit``."""

    def test_the_configured_idle_exit_reaches_the_spawned_serve(
        self, install: Install
    ) -> None:
        install.write_config(serve_idle_exit_seconds=1234)
        session_id = "c3c3c3c3-c3c3-43c3-83c3-c3c3c3c3c3c3"

        started = install.hook(install.event("SessionStart", session_id, source="startup"))

        assert "stopReason" not in started, f"the session was refused at start: {started}"
        pid = install.wait_for_one_serve()
        assert _idle_exit_of(_cmdline(pid)) == 1234.0, (
            "serve_idle_exit_seconds=1234 in config.json did not reach the "
            f"spawned serve: {_cmdline(pid)}"
        )

    def test_a_config_without_the_key_runs_the_serve_with_a_one_hour_idle_exit(
        self, install: Install
    ) -> None:
        session_id = "d4d4d4d4-d4d4-44d4-84d4-d4d4d4d4d4d4"

        started = install.hook(install.event("SessionStart", session_id, source="startup"))

        assert "stopReason" not in started, f"the session was refused at start: {started}"
        pid = install.wait_for_one_serve()
        assert _idle_exit_of(_cmdline(pid)) == _DEFAULT_IDLE_EXIT_SECONDS

    def test_the_configured_idle_exit_is_kept_when_the_config_is_saved_again(
        self, install: Install
    ) -> None:
        """The key is a config field: loading and saving the config keeps it."""
        install.write_config(serve_idle_exit_seconds=1234)

        config_mod.save(config_mod.load(install.config_dir), install.config_dir)

        saved = json.loads((install.config_dir / "config.json").read_text(encoding="utf-8"))
        assert saved.get("serve_idle_exit_seconds") == 1234, (
            f"saving the loaded config dropped serve_idle_exit_seconds: {saved}"
        )


class TestAnUnstartableServeIsTheFailModeVerdictOnPreToolUse:
    """A serve that will not start: closed denies tool calls, open allows them."""

    def _pre_tool_use_after_a_refused_start(
        self, install: Install, fail_mode: str, session_id: str
    ) -> dict[str, Any]:
        broken = install.home / "broken-policies.yaml"
        broken.write_text("not: [valid, manifest yaml\n", encoding="utf-8")
        install.write_config(policy_file=str(broken), fail_mode=fail_mode)

        install.hook(install.event("SessionStart", session_id, source="startup"))
        assert install.serve_pids() == [], "an unstartable serve is running"
        return install.hook(
            install.event(
                "PreToolUse",
                session_id,
                tool_name="Bash",
                tool_input={"command": "ls"},
                tool_use_id="tool-use-unstartable-serve",
            )
        )

    def test_closed_mode_denies_the_tool_call(self, install: Install) -> None:
        response = self._pre_tool_use_after_a_refused_start(
            install, "closed", "e5e5e5e5-e5e5-45e5-85e5-e5e5e5e5e5e5"
        )

        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"fail_mode=closed let a tool call through with no serve: {response}"
        )

    def test_open_mode_allows_the_tool_call(self, install: Install) -> None:
        response = self._pre_tool_use_after_a_refused_start(
            install, "open", "f6f6f6f6-f6f6-46f6-86f6-f6f6f6f6f6f6"
        )

        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") not in ("deny", "ask"), (
            f"fail_mode=open blocked a tool call because the serve could not start: {response}"
        )


def test_a_tool_hook_starts_the_missing_sidecar_and_governs_the_call(install: Install) -> None:
    session_id = 'mid-session-install'
    response = install.hook(install.event(
        'PreToolUse', session_id, tool_name='Bash',
        tool_input={'command': 'rm -rf /'}, tool_use_id='blocked-call',
    ))
    assert response['hookSpecificOutput']['permissionDecision'] == 'deny', response
    install.wait_for_one_serve()
    allowed = install.hook(install.event(
        'PreToolUse', session_id, tool_name='Bash',
        tool_input={'command': 'git status'}, tool_use_id='safe-call',
    ))
    assert allowed == {}


def test_denial_is_logged_by_real_session_serve(install: Install) -> None:
    session_id = 'denial-audit'
    trace = install.config_dir / 'trace.jsonl'
    install.write_config(log_location=str(trace), log_format='jsonl')
    started = install.hook(install.event('SessionStart', session_id, source='startup'))
    assert 'stopReason' not in started
    event = install.event('PreToolUse', session_id, tool_name='Bash',
                          tool_input={'command': 'rm -rf /'}, tool_use_id='denied-call')
    for _ in range(2):
        result = install.hook(event)
        assert result['hookSpecificOutput']['permissionDecision'] == 'deny'
    install.hook(install.event('SessionEnd', session_id, reason='prompt_input_exit'))
    log = (install.config_dir / 'session.log').read_text()
    assert log.count('BLOCKED') == 1
    assert 'policy: No recursive delete of root, severity: critical' in log
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    assert steps[-1]['kind'] == 'task.error'
    assert steps[-1]['properties']['error'] == 'hard policy block recovered by host'
