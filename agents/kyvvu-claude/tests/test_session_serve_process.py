"""One ``kyvvu-serve`` per Claude session: started at SessionStart, stopped at SessionEnd.

The per-session design specifies (option chosen 2026-11-12) that one ``kyvvu-serve``
process runs **per Claude session/conversation** -- not a per-user
launchd/systemd service: SessionStart spawns it on a per-session Unix socket
under the per-user runtime dir (``$XDG_RUNTIME_DIR/kyvvu-claude/serve/
<session-digest>.sock`` -- short by construction, because the AF_UNIX cap
leaves a deep state dir no room for it), with the token, pid and log under
the secure state dir beside it (all private), the hooks then talk to it
through ``kyvvu_claude.serve_client``, and SessionEnd ends the task and stops
the process, with ``--idle-exit`` reaping one whose session died without
SessionEnd. ``kyvvu-serve`` stays framework-agnostic: the policy source comes
from the kyvvu-claude config as flags, and the API key rides in the child's
environment, never its argv.

These integration tests drive the real handlers -- ``hooks.handle_session_start``
and ``hooks.handle_session_end``, in threads, the way the resident composition
calls them -- against a ``--local``-shaped config (a manifest as the policy
source, no account) with the state dir in a temporary directory, and assert
what a session would observe:

- a SessionStart leaves one live ``kyvvu-serve`` answering ``health()`` on a
  mode-0600 socket with a mode-0600 token file, and a second SessionStart for
  the same session reuses the same process rather than replacing it;
- two concurrent SessionStarts for one session start exactly one process;
- SessionEnd ends the task and the process exits, removing the socket, within
  five seconds -- and a SessionEnd whose server never started is not an error;
- with the idle timeout at one second and no SessionEnd, the process exits on
  its own;
- a platform-sourced session's serve stays alive serving its fetched policies,
  and the configured API key never appears in the child process's argv -- it
  rides in the child's environment alone;
- a serve that cannot start (a policy file that does not parse) surfaces as
  the configured ``fail_mode`` verdict on the hook, with the serve log named
  in the message -- never as an exception.

Every test that waits on a deadline stops itself: a waiter that misses its
deadline fails the test instead of blocking on the process it started, and
the fixture reaps whatever it leaked, so while the behaviour is missing the
suite cannot hang on a spawned server.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import stat
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from kyvvu_claude import (
    bundled_manifest_path,
    config as config_mod,
    session_handlers as hooks,
    serve_process,
    session as session_mod,
)
from kyvvu_claude.serve_client import ServeRejected
from tests._platform_server import PlatformServer

pytestmark = pytest.mark.skipif(
    not hasattr(os, "kill") or not hasattr(signal, "SIGTERM"),
    reason="a per-session serve process needs POSIX signals",
)

#: Wall-clock budgets, each a little above the limit the design names so the
#: failure mode is "the behaviour is missing", never a loaded host: a spawned
#: serve must answer within its 5 s readiness budget, SessionEnd must reap it
#: within 5 s, and a 1 s idle exit must fire within 15 s.
_SERVE_DIR_NAME = "serve"
_READINESS_SECONDS = 10.0
_SHUTDOWN_SECONDS = 5.0
_IDLE_EXIT_SECONDS = 1
_IDLE_DEADLINE_SECONDS = 15.0


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - not our process, but alive
        return True
    return True


def _await_health_answers(client_factory: Any, deadline_seconds: float) -> None:
    """Return once the spawned serve answers health(), or fail at the deadline."""
    deadline = time.monotonic() + deadline_seconds
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            client_factory().health(timeout=1.0)
            return
        except Exception as exc:  # not up yet: refused, unreachable, no socket
            last = exc
            time.sleep(0.05)
    pytest.fail(
        f"the session's kyvvu-serve never answered health() within "
        f"{deadline_seconds:.0f}s ({type(last).__name__}: {last})"
    )


def _await_socket_gone(path: Path, deadline_seconds: float) -> None:
    deadline = time.monotonic() + deadline_seconds
    while time.monotonic() < deadline:
        if not path.exists():
            return
        time.sleep(0.05)
    pytest.fail(f"the serve socket {path} was not removed within {deadline_seconds:.0f}s")


class _SessionServe:
    """What a session's hooks can observe of their per-session ``kyvvu-serve``.

    The paths are read from the state dir the way the design names them, never
    from the module under test, so the layout is asserted rather than echoed.
    """

    def __init__(self, config_dir: Path, session_id: str) -> None:
        self.config_dir = config_dir
        self.session_id = session_id

    def paths(self, suffix: str) -> list[Path]:
        # The socket binds under the per-user runtime dir (its path must fit
        # the AF_UNIX cap however deep the state dir); the token, pid and log
        # stay under the state dir's serve directory.
        if suffix == ".sock":
            from kyvvu_claude import serve_process

            serve_dir = serve_process._runtime_socket_dir()
        else:
            serve_dir = self.config_dir / _SERVE_DIR_NAME
        if not serve_dir.is_dir():
            return []
        return sorted(serve_dir.glob(f"*{suffix}"))

    def socket(self) -> Path:
        socks = self.paths(".sock")
        assert len(socks) == 1, (
            f"expected the session's one serve socket under the runtime dir, found {socks}"
        )
        return socks[0]

    def token_file(self) -> Path:
        tokens = self.paths(".t")
        assert len(tokens) == 1, f"expected one serve token file, found {tokens}"
        return tokens[0]

    def pid(self) -> int | None:
        """The live pid the session's ``.pid`` file names, or ``None``.

        ``None`` covers both ends of the lifecycle the criteria name: the
        file was never written, and the file named a process that is gone.
        """
        pid_files = self.paths(".p")
        if len(pid_files) != 1:
            return None
        try:
            pid = int(pid_files[0].read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None
        return pid if _pid_alive(pid) else None

    def client(self) -> Any:
        from kyvvu_claude.serve_client import ServeClient

        return ServeClient(self.socket(), self.token_file())

    def health_answers(self) -> bool:
        try:
            self.client().health(timeout=1.0)
            return True
        except Exception:
            return False

    def wait_healthy(self) -> None:
        _await_health_answers(self.client, _READINESS_SECONDS)

    def end_task(self, task_id: str, agent_id: str) -> None:
        self.client().end_task(task_id, agent_id, timeout=2.0)

    def stop_leftover(self) -> None:
        """Reap whatever a failed test left behind, so the suite never leaks."""
        pid = self.pid()
        if pid is None:
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.05)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


@pytest.fixture(autouse=True)
def _no_ambient_engine_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ``KV_*`` from the developer's shell may reach a spawned serve."""
    for name in (
        "KV_API_URL",
        "KV_API_KEY",
        "KV_AGENT_KEY",
        "KV_POLICY_FILE",
        "KV_LOG_LOCATION",
        "KV_LOG_FORMAT",
        "KV_INCIDENT_LOCATION",
        "KV_INSTANCE_ID",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def session_state(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """A ``--local``-shaped install in a temporary state dir, observed and reaped.

    The config is the shape ``kyvvu claude setup --local`` writes -- a real
    manifest as ``policy_file``, no account -- with the session's own stable
    agent key as the agent id. The token guard the socket relies on comes
    with it, as a mode-0600 file any token-aware route requires.
    """
    # The serve socket binds under the per-user runtime dir, shared across a
    # host's sessions; point it at this test's own tmpdir so a leaked socket
    # from another run (or a parallel test) is never read as this session's.
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg-runtime"))
    config_dir = tmp_path / "claude-state"
    config_dir.mkdir()
    config = config_mod.Config(
        api_url="",
        api_key="",
        agent_id="claude-code-testhost-tester",
        agent_key="claude-code-testhost-tester",
        enforce=True,
        fail_mode="closed",
        environment="development",
        log_location="none",
        policy_file=str(bundled_manifest_path()),
    )
    config_mod.save(config, config_dir)
    token_file = config_dir / "sidecar.token"
    token_file.write_text(secrets.token_hex(16) + "\n", encoding="utf-8")
    token_file.chmod(0o600)
    state: dict[str, Any] = {"config_dir": config_dir, "sessions": []}
    try:
        yield state
    finally:
        for session_id in state["sessions"]:
            _SessionServe(config_dir, session_id).stop_leftover()
        monkeypatch.undo()


def _start_session(state: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Deliver the SessionStart event Claude Code sends, in the service's thread.

    A thread, because the resident composition calls the handler through
    ``anyio.to_thread.run_sync``; a hook subprocess would do the same work in
    its own process. Either way the observable contract is the serve process
    and its files.
    """
    state["sessions"].append(session_id)
    event = {
        "hook_event_name": "SessionStart",
        "session_id": session_id,
        "source": "startup",
        "cwd": "/Users/dev/project",
    }
    box: dict[str, Any] = {}

    def run() -> None:
        box["result"] = hooks.handle_session_start(event, config_dir=state["config_dir"])

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=60)
    assert not thread.is_alive(), "SessionStart did not answer within 60s"
    return box["result"]


def _end_session(state: dict[str, Any], session_id: str, reason: str = "other") -> dict[str, Any]:
    event = {
        "hook_event_name": "SessionEnd",
        "session_id": session_id,
        "reason": reason,
        "cwd": "/Users/dev/project",
    }
    box: dict[str, Any] = {}

    def run() -> None:
        box["result"] = hooks.handle_session_end(event, config_dir=state["config_dir"])

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=60)
    assert not thread.is_alive(), "SessionEnd did not answer within 60s"
    return box["result"]


class TestSessionStartSpawnsTheSessionServe:
    """Criterion 1: SessionStart leaves a live, private, answering serve."""

    def test_session_start_leaves_a_live_serve_on_a_private_socket(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "11111111-1111-4111-8111-111111111111"
        started = _start_session(session_state, session_id)

        assert "stopReason" not in started, f"the session was refused at start: {started}"
        serve = _SessionServe(session_state["config_dir"], session_id)
        serve.wait_healthy()

        socket_mode = _mode(serve.socket())
        assert socket_mode == 0o600, f"the session socket is mode {socket_mode:04o}, not 0600"
        token_mode = _mode(serve.token_file())
        assert token_mode == 0o600, f"the session token file is mode {token_mode:04o}, not 0600"

    def test_session_start_records_the_task_start_on_the_served_task(
        self, session_state: dict[str, Any]
    ) -> None:
        """The serve owns the task from here: /end_task accepts only an open one.

        The serve routes refuse ``/end_task`` for a task they never saw opened
        (409), so the pairing is observable both ways around: the session's
        real task -- whose ``task.start`` SessionStart recorded through
        ``serve_client.record`` -- can be ended, and a task whose start was
        never recorded cannot.
        """
        session_id = "22222222-2222-4222-8222-222222222222"
        started = _start_session(session_state, session_id)
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        serve = _SessionServe(session_state["config_dir"], session_id)
        serve.wait_healthy()

        state = session_mod.load_session(session_id, session_state["config_dir"])
        assert state is not None, "SessionStart left no session state naming its task"
        agent_id = "claude-code-testhost-tester"

        with pytest.raises(ServeRejected) as excinfo:
            serve.end_task("never-opened-task", agent_id)
        assert excinfo.value.status == 409, (
            f"the serve must refuse to end a task it never opened; got "
            f"HTTP {excinfo.value.status}"
        )

        serve.end_task(state.task_id, agent_id)


class TestSessionStartIsIdempotent:
    """Criteria 2 and 3: one serve per session, however many SessionStarts arrive."""

    def test_a_second_session_start_reuses_the_same_process(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "33333333-3333-4333-8333-333333333333"
        _start_session(session_state, session_id)
        serve = _SessionServe(session_state["config_dir"], session_id)
        serve.wait_healthy()
        first_pid = serve.pid()
        assert first_pid is not None, "SessionStart left no live pid to reuse"

        _start_session(session_state, session_id)

        assert serve.pid() == first_pid, (
            f"a duplicate SessionStart replaced the session's serve "
            f"(pid {first_pid} became {serve.pid()}) instead of reusing it"
        )
        assert serve.health_answers(), "the reused serve no longer answers health()"

    def test_concurrent_session_starts_start_exactly_one_process(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "44444444-4444-4444-8444-444444444444"
        results: list[dict[str, Any]] = [{} for _ in range(2)]
        barrier = threading.Barrier(2)

        def start(index: int) -> None:
            barrier.wait(timeout=30)
            results[index] = _start_session(session_state, session_id)

        threads = [threading.Thread(target=start, args=(i,), daemon=True) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=90)
        assert all(not thread.is_alive() for thread in threads), (
            "two concurrent SessionStarts did not both answer within 90s"
        )

        assert all("stopReason" not in result for result in results), (
            f"a concurrent SessionStart was refused: {results}"
        )
        serve = _SessionServe(session_state["config_dir"], session_id)
        pid_files = serve.paths(".p")
        assert len(pid_files) == 1, (
            f"two concurrent SessionStarts left {len(pid_files)} pid files, not one"
        )
        assert len(serve.paths(".sock")) == 1, (
            "two concurrent SessionStarts left more than one session socket"
        )
        pid = serve.pid()
        assert pid is not None, "two concurrent SessionStarts left no live serve"
        assert serve.health_answers(), "the one serve does not answer health()"
        time.sleep(0.5)
        assert serve.pid() == pid, (
            f"the session's serve was replaced after the concurrent starts "
            f"(pid {pid} became {serve.pid()})"
        )


class TestSessionEndStopsTheSessionServe:
    """Criterion 4: SessionEnd ends the task and reaps the process, promptly."""

    def test_session_end_removes_process_and_socket_within_five_seconds(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "55555555-5555-4555-8555-555555555555"
        _start_session(session_state, session_id)
        serve = _SessionServe(session_state["config_dir"], session_id)
        serve.wait_healthy()
        pid = serve.pid()
        assert pid is not None, "SessionStart left no live pid for SessionEnd to stop"
        socket_path = serve.socket()

        _end_session(session_state, session_id)

        deadline = time.monotonic() + _SHUTDOWN_SECONDS
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.05)
        assert not _pid_alive(pid), (
            f"the session's serve (pid {pid}) was still running {_SHUTDOWN_SECONDS:.0f}s "
            "after SessionEnd"
        )
        _await_socket_gone(socket_path, _SHUTDOWN_SECONDS)

    def test_session_end_without_a_started_serve_is_not_an_error(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "66666666-6666-4666-8666-666666666666"
        result = _end_session(session_state, session_id)
        assert isinstance(result, dict), f"SessionEnd did not answer a hook response: {result!r}"


class TestIdleExitReapsAnOrphanedServe:
    """Criterion 5: no SessionEnd and no requests, and the serve exits on its own."""

    def test_an_idle_serve_exits_without_a_session_end(
        self, session_state: dict[str, Any]
    ) -> None:
        session_id = "77777777-7777-4777-8777-777777777777"
        # The configured idle timeout reaches the spawned serve: with it at
        # one second and no SessionEnd ever arriving, the process must reap
        # itself. The field is named by the design; set it as a user would.
        config_dir = session_state["config_dir"]
        config = config_mod.load(config_dir)
        config.serve_idle_exit_seconds = _IDLE_EXIT_SECONDS
        config_mod.save(config, config_dir)

        _start_session(session_state, session_id)
        serve = _SessionServe(session_state["config_dir"], session_id)
        serve.wait_healthy()
        pid = serve.pid()
        assert pid is not None, "SessionStart left no live pid to go idle"

        deadline = time.monotonic() + _IDLE_DEADLINE_SECONDS
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.1)
        assert not _pid_alive(pid), (
            f"with a {_IDLE_EXIT_SECONDS}s idle exit and no SessionEnd, the session's "
            f"serve (pid {pid}) was still running {_IDLE_DEADLINE_SECONDS:.0f}s later"
        )


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="reading another process's argv needs Linux /proc")
class TestTheApiKeyNeverReachesTheChildArgv:
    """Criterion 6: the API key rides in the child's environment, never its argv."""

    @pytest.mark.real_policy_fetch
    def test_the_api_key_does_not_appear_in_the_serve_argv(
        self, session_state: dict[str, Any]
    ) -> None:
        """A platform-sourced session's serve carries the key in its environment alone.

        The stub platform answers the serve's policy fetch with the bundled
        manifest's policies, so the serve comes up and stays up for reasons
        unrelated to the argv check -- the key's absence from argv is asserted
        against the live process, not an exited one that happened never to
        leak it.
        """
        session_id = "88888888-8888-4888-8888-888888888888"
        api_key = "KvKey-spawn-argv-secret-0123456789abcdef"  # gitleaks:allow
        platform = PlatformServer()
        try:
            manifest = yaml.safe_load(
                bundled_manifest_path().read_text(encoding="utf-8")
            )
            platform.policy_replies = [
                (
                    200,
                    [
                        {**policy, "id": index, "enabled": True}
                        for index, policy in enumerate(manifest["policies"], start=1)
                    ],
                    {},
                )
            ]
            config_file = session_state["config_dir"] / "config.json"
            saved = json.loads(config_file.read_text(encoding="utf-8"))
            saved.update(
                {
                    "api_url": platform.url,
                    "api_key": api_key,
                    "agent_key": "claude-code-testhost-tester",
                    "policy_file": "",
                }
            )
            config_file.write_text(json.dumps(saved), encoding="utf-8")

            _start_session(session_state, session_id)
            serve = _SessionServe(session_state["config_dir"], session_id)
            serve.wait_healthy()
            pid = serve.pid()
            assert pid is not None, (
                "SessionStart left no live serve process whose argv could be read"
            )

            argv = (Path("/proc") / str(pid) / "cmdline").read_bytes().split(b"\0")
            assert api_key.encode() not in argv, (
                "the session's API key is an argv entry of its serve process; "
                "it must ride in the child's environment alone"
            )
        finally:
            platform.close()


class TestTheSocketFitsTheAfUnixBudgetHoweverDeepTheStateDir:
    """The socket binds under the per-user runtime dir, not the state dir.

    The kernel caps an AF_UNIX path at ``_AF_UNIX_PATH_MAX`` bytes, and the
    state dir's depth is the user's: a home a few characters deeper than
    usual pushed ``<config_dir>/serve/<digest>.sock`` over the cap, the spawn
    was refused, and under ``fail_mode=open`` the session ran ungoverned.
    The socket therefore binds under ``$XDG_RUNTIME_DIR`` (the per-user,
    mode-0700 tmpfs the OS provides for private sockets), which is short by
    construction; the token, pid and log stay in the state dir.
    """

    def test_the_socket_leaves_the_state_dir_for_the_runtime_dir(self) -> None:
        from kyvvu_claude import serve_process
        from kyvvu_claude.sidecar import _AF_UNIX_PATH_MAX

        session_id = "44444444-4444-4444-8444-444444444444"
        # A state dir far deeper than the AF_UNIX cap on its own: the socket
        # path must not depend on it at all.
        config_dir = Path("/h") / ("u" * 200) / ".kyvvu/integrations/claude-code"
        paths = serve_process._paths(config_dir, session_id)

        assert paths.socket.name.endswith(".sock")
        assert paths.socket.parent == serve_process._runtime_socket_dir()
        assert len(str(paths.socket).encode("utf-8")) < _AF_UNIX_PATH_MAX, (
            f"the runtime-dir socket must fit the AF_UNIX cap: {paths.socket} "
            f"is already {len(str(paths.socket).encode('utf-8'))} bytes"
        )
        # The token, pid and log keep their per-session names in the state dir.
        assert [path.suffix for path in (paths.token, paths.pid, paths.log)] == [".t", ".p", ".log"]
        for path in (paths.token, paths.pid, paths.log):
            assert path.parent == config_dir / "serve"

    def test_two_installs_with_one_session_id_bind_different_sockets(self) -> None:
        """The runtime dir is shared by every install of one user, so the
        socket name must carry the install: otherwise a second state dir
        running the same session id sweeps and rebinds the first one's socket,
        and its live serve stops answering."""
        from kyvvu_claude import serve_process

        session_id = "s1"
        first = serve_process._paths(Path("/h/a/.kyvvu-claude"), session_id)
        second = serve_process._paths(Path("/h/b/.kyvvu-claude"), session_id)

        assert first.socket != second.socket


class TestAnUnstartableServeBecomesTheFailModeVerdict:
    """Criterion 7: a serve that cannot start is a verdict, not an exception."""

    def _session_start_with_a_broken_policy_file(
        self, session_state: dict[str, Any], fail_mode: str
    ) -> dict[str, Any]:
        config_dir = session_state["config_dir"]
        broken = config_dir / "broken-policies.yaml"
        broken.write_text("not: [valid, manifest yaml\n", encoding="utf-8")
        config_file = config_dir / "config.json"
        saved = json.loads(config_file.read_text(encoding="utf-8"))
        saved.update({"policy_file": str(broken), "fail_mode": fail_mode})
        config_file.write_text(json.dumps(saved), encoding="utf-8")
        return _start_session(session_state, "99999999-9999-4999-8999-999999999999")

    def test_closed_mode_refuses_the_session_when_serve_cannot_start(
        self, session_state: dict[str, Any]
    ) -> None:
        started = self._session_start_with_a_broken_policy_file(session_state, "closed")

        assert started.get("continue") is False, (
            f"fail_mode=closed let a session start whose serve never came up: {started}"
        )
        reason = started.get("stopReason", "")
        assert isinstance(reason, str) and reason.strip(), (
            f"the fail-closed refusal must say what failed, not deny silently: {started}"
        )

    def test_open_mode_allows_the_session_when_serve_cannot_start(
        self, session_state: dict[str, Any]
    ) -> None:
        started = self._session_start_with_a_broken_policy_file(session_state, "open")

        assert started.get("continue") is not False, (
            f"fail_mode=open refused a session whose serve never came up: {started}"
        )

    def test_open_mode_banner_says_the_session_is_ungoverned(
        self, session_state: dict[str, Any]
    ) -> None:
        """A serve that never started must not be bannered as monitoring.

        The session starts (``fail_mode=open``), but its serve never did, so
        its tool calls meet no engine and keep no history. The banner is the
        one channel the user reliably sees: it must say NOT ENFORCING rather
        than claim a monitoring that is not happening.
        """
        started = self._session_start_with_a_broken_policy_file(session_state, "open")

        context = started.get("hookSpecificOutput", {}).get("additionalContext", "")
        assert "NOT ENFORCING" in context, (
            f"a session whose serve never started was bannered as governed: {context}"
        )
        assert "Compliance monitoring active" not in context, (
            f"a serve-less session claimed monitoring it does not have: {context}"
        )


class TestTheSessionServeWritesOnlyPrivateFiles:
    """The serve's own files are 0600 whatever the user's umask.

    The trial of the 1.1.0 wheels found ``trace.jsonl`` and the serve's pid
    file at 0644 under a umask of 022, while ``kyvvu claude status`` requires
    0600 and reports them as insecure: the serve inherited the hook's umask.
    """

    def test_pid_and_local_trace_files_are_0600_under_umask_022(
        self, session_state: dict[str, Any]
    ) -> None:
        config_dir = session_state["config_dir"]
        trace = config_dir / "trace.jsonl"
        config = config_mod.load(config_dir)
        config.log_location = str(trace)
        config_mod.save(config, config_dir)
        session_id = "99999999-9999-4999-8999-999999999999"

        previous = os.umask(0o022)
        try:
            started = _start_session(session_state, session_id)
            assert "stopReason" not in started, started
            serve = _SessionServe(config_dir, session_id)
            serve.wait_healthy()
            pid_file = serve_process._paths(config_dir, session_id).pid
            pid_mode = _mode(pid_file)
            _end_session(session_state, session_id)
        finally:
            os.umask(previous)

        assert pid_mode == 0o600, f"the serve's pid file is mode {pid_mode:04o}, not 0600"
        assert trace.is_file(), "the session exported nothing to the local trace file"
        trace_mode = _mode(trace)
        assert trace_mode == 0o600, f"the local trace file is mode {trace_mode:04o}, not 0600"


def test_session_serve_keeps_registered_tool_names_in_private_traces(
    session_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    from kyvvu_claude.mapper import map_tool_to_behavior

    monkeypatch.setenv("KV_LOG_PAYLOADS", "metadata_only")
    root = session_state["config_dir"]
    cfg = config_mod.load(root)
    trace = tmp_path / "private-trace.jsonl"
    cfg.log_location = str(trace)
    config_mod.save(cfg, root)
    sid = "private-tool-names"
    started = _start_session(session_state, sid)
    assert "stopReason" not in started, started
    state = session_mod.load_session(sid, root)
    client = _SessionServe(root, sid).client()
    for index, name in enumerate(("Read", "private-input-name")):
        behavior = map_tool_to_behavior(name, {"file_path": str(tmp_path / "private")}, state.task_id, index + 2,
                                        cfg.agent_id, tool_output="private-output")
        client.record(behavior.model_copy(update={"action_id": f"tool-{index}"}))
    _end_session(session_state, sid)
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    names = [step["step_name"] for step in steps]
    assert "Read" in names
    assert "private-input-name" not in names
