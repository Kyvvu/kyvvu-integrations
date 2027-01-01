"""One generation of kyvvu-serve per Claude session.

Lifecycle, token, pid and log are private persistent files under the
integration config directory. Only the Unix socket lives in the runtime dir.
A clean stop records whether governance can restart without losing history.
SessionStart may reuse a live generation or replace a clean empty one.
Claims carry random ownership and
generation ids, checked under a separate lifecycle lock before mutation.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kyvvu_claude import config as config_mod
from kyvvu_claude import serve_lifecycle as lifecycle
from kyvvu_claude import serve_settings
from kyvvu_claude import policy_cache
from kyvvu_claude import serve_client
from kyvvu_claude import session as session_mod
from kyvvu_claude.secure_storage import secure_dir, secure_write

__all__ = [
    "READINESS_SECONDS",
    "StartRefused",
    "ensure_started",
    "stop",
]

#: The directory under the config dir holding the per-session serve files.
_SERVE_DIR_NAME = "serve"

#: How long ``ensure_started`` waits for a spawned serve to answer
#: ``health()`` before the start is a refusal (with the serve log named). The
#: same bound the hooks retry a transient task.start record refusal against.
READINESS_SECONDS = 5.0

#: How long ``stop`` waits on a SIGTERM'd serve before a SIGKILL. The serve
#: owns the task from SessionStart on; ending it flushes through the lifespan
#: teardown, so this sits just above the engine's bounded exit flush.
_STOP_SECONDS = 5.0

#: Bound how long hooks yield to a concurrent start. Expiry returns the
#: fallback without replacing a live claimant or sweeping its generation.
_CLAIM_WAIT_SECONDS = 2 * READINESS_SECONDS

class StartRefused(RuntimeError):
    """The session's serve could not be started or reused; the message names the log."""


@dataclass(frozen=True)
class _Paths:
    """One session's serve files under the config dir."""

    socket: Path
    token: Path
    pid: Path
    claim: Path
    log: Path
    lifecycle: Path
    lock: Path


def _digest(session_id: str) -> str:
    """A bounded file-stem for the session; the lifecycle record holds its id.

    Sixteen hex characters (64 bits) is collision room enough for the sessions
    one user runs.
    """
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def _runtime_socket_dir() -> Path:
    """The per-user directory the session sockets bind under.

    ``$XDG_RUNTIME_DIR`` when set -- the per-user, mode-0700 tmpfs the OS
    provides for private sockets, kept short by construction -- and the
    platform temp dir otherwise. An AF_UNIX path is capped at
    :data:`_AF_UNIX_PATH_MAX` bytes, and this directory is what keeps the
    socket path within it: the state dir's depth is the user's, and a deep
    one would leave no room for the name.
    """
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return Path(base) / "kyvvu-claude" / _SERVE_DIR_NAME


def _paths(config_dir: Path, session_id: str) -> _Paths:
    """Return the session's serve file paths without creating anything.

    The token, pid and log live under the secure state dir; the socket lives
    under :func:`_runtime_socket_dir`, because it is the one file whose path
    must fit the AF_UNIX cap no matter how deep the state dir is. The runtime
    dir is shared by every install of the user, so the socket's name also
    hashes the state dir: two installs running one session id must not sweep
    and rebind each other's socket.
    """
    digest = _digest(session_id)
    root = config_dir / _SERVE_DIR_NAME
    socket_stem = _digest(f"{config_dir.absolute()}\0{session_id}")
    return _Paths(
        socket=_runtime_socket_dir() / f"{socket_stem}.sock",
        token=root / f"{digest}.t",
        pid=root / f"{digest}.p",
        claim=root / f"{digest}.s",
        log=root / f"{digest}.log",
        lifecycle=root / f"{digest}.lifecycle.json",
        lock=root / f"{digest}.lock",
    )


def _client(paths: _Paths) -> serve_client.ServeClient:
    return serve_client.ServeClient(paths.socket, paths.token)


def _pid_alive(pid: int) -> bool:
    """Whether the OS reports a live process, without sending it a signal."""
    return lifecycle.process_identity(pid) is not None


def _remove_files(paths: _Paths, generation: str, owner: str) -> None:
    """Sweep only under the current claim's ownership and lifecycle lock."""
    record = lifecycle.read(paths.lifecycle)
    if record is None or record.get('generation') != generation or record.get('owner') != owner:
        return
    for path in (paths.socket, paths.pid, paths.claim):
        path.unlink(missing_ok=True)


def _kyvvu_executable() -> str:
    """The installed ``kyvvu`` console script this process runs under.

    The one beside the running interpreter, so an install inside a virtualenv
    spawns the same environment the hooks run from; PATH only as the fallback.
    """
    beside_python = Path(sys.executable).with_name("kyvvu-serve")
    if beside_python.exists():
        return str(beside_python)
    found = shutil.which("kyvvu-serve")
    if found is None:
        raise StartRefused(
            "the 'kyvvu-serve' console script is not installed beside this Python "
            "interpreter or on PATH"
        )
    return found


def _serve_argv(
    cfg: config_mod.Config, paths: _Paths, executable: str, config_dir: Path
) -> list[str]:
    """Start the engine with Claude's event endpoint and the configured source.

    Credentials travel only in the child's environment. The sidecar fetches
    platform policies itself and shares the integration's last-good cache.
    """
    argv = [
        executable,
        "--extension", "kyvvu_claude.serve_events:install",
        "--uds",
        str(paths.socket),
        "--token-file",
        str(paths.token),
        "--idle-exit",
        str(float(cfg.serve_idle_exit_seconds)),
    ]
    # The serve owns the session's trace export: its runner must
    # resolve the same sink the hook's flush resolved, and for a cache-sourced
    # serve "auto" resolves to stdout instead. The env carries the resolution
    # (``KV_LOG_LOCATION``), never the argv -- the URL may embed a credential.
    if cfg.effective_policy_file:
        argv += ["--policy-file", cfg.effective_policy_file]
    elif cfg.api_key:
        argv += [
            "--agent-key", cfg.agent_key, "--api-url", cfg.api_url,
            "--policy-cache-path", str(policy_cache.cache_path(config_dir)), "--allow-ungoverned",
        ]
    else:
        argv += ["--policy-cache-path", str(policy_cache.cache_path(config_dir)), "--allow-ungoverned"]
    return argv


def _spawn_probe(cfg: config_mod.Config) -> None:
    """Refuse, up front, a serve the spawn could only fail more slowly.

    Two checks the spawn itself would report only as an opaque readiness
    timeout or a failed launcher. A ``policy_file`` source is read *here*,
    through the CLI's own loader, so a manifest that does not parse is the
    fail_mode verdict on the hook -- not a dead serve log after a wasted
    readiness wait. A platform source is *not* probed: the serve's runner
    applies its own fail_mode to an unreachable platform and stays up, and
    a reachability probe would only duplicate the platform fetch.
    """
    _kyvvu_executable()
    if cfg.effective_policy_file:
        try:
            from kyvvu_engine.serve import flag_policy_files
        except ImportError as exc:  # The engine is a hard dependency; this is defensive
            raise StartRefused(
                f"the kyvvu-serve CLI could not be imported ({exc})"
            ) from exc
        try:
            flag_policy_files([cfg.effective_policy_file])
        except (OSError, ValueError) as exc:
            raise StartRefused(
                f"the session's policy file cannot be used ({exc})"
            ) from exc


#: The double-fork launcher that orphans the serve to init. Run as
#: ``python -I -c _LAUNCHER <pid_file> <log> <argv...>`` in a fresh interpreter
#: (single-threaded, so its ``os.fork`` is safe). The child forks the serve
#: and exits, so the serve is a grandchild the launcher never owns; orphaned,
#: it is reparented to init, which reaps it when it exits. That matters for
#: the hooks' caller: a serve that stayed this process's child would linger as
#: a zombie after ``--idle-exit`` and answer ``os.kill(pid, 0)`` forever, and
#: the SessionEnd/idle polls would read a stopped serve as running.
_LAUNCHER = """
import os, sys, tempfile

pid_file, log = sys.argv[1], sys.argv[2]
argv = sys.argv[3:]

pid = os.fork()
if pid > 0:
    # Launcher parent: reap the immediate child and exit. The serve is the
    # child's child, not the launcher's, so this is the only wait needed.
    os.waitpid(pid, 0)
    sys.exit(0)
# Immediate child: fork the serve and exit, orphaning it to init.
if os.fork() > 0:
    os._exit(0)
# Grandchild (the serve): its own session, detached from any hook's process
# group, then exec. A hook killed by Claude Code does not take it down.
os.setsid()
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(pid_file))
with os.fdopen(fd, "w") as f:
    f.write(str(os.getpid()))
os.replace(tmp, pid_file)
fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
os.dup2(fd, 1)
os.dup2(fd, 2)
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
os.execvp(argv[0], argv)
"""


def _read_spawned_pid(pid_file: Path) -> int:
    """Read the pid the launcher wrote, waiting briefly for the grandchild.

    The launcher's parent exits the moment it has reaped its one child, but
    the serve -- that child's child -- writes its own pid a moment later, so
    the file can lag the launcher's return by a scheduling slice. Poll
    briefly rather than fail a spawn that succeeded.
    """
    deadline = time.monotonic() + 5.0
    while True:
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if pid > 0:
                return pid
        except (FileNotFoundError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise StartRefused(f"kyvvu-serve did not report its pid at {pid_file}")
        time.sleep(0.01)


def _spawn(cfg: config_mod.Config, paths: _Paths, session_id: str, config_dir: Path) -> int:
    """Spawn the session's serve detached; return its pid.

    The serve is started through the double-fork ``_LAUNCHER`` so it is
    orphaned to init in its own session: it outlives the hook that started
    it, Claude Code killing a hook's process tree does not take it down, and
    init reaps it when it exits -- so an idle exit never leaves a zombie in
    this process to answer signal 0 as if it were still running. Stdio goes
    to the per-session log: a serve that will not start (a policy file that
    does not parse) says why there, and the refusal message names it.
    """
    executable = _kyvvu_executable()
    argv = _serve_argv(cfg, paths, executable, config_dir)
    env = dict(os.environ)
    env["KYVVU_CLAUDE_CONFIG_DIR"] = str(config_dir)
    env["KYVVU_CLAUDE_SESSION_ID"] = session_id
    record = lifecycle.read(paths.lifecycle)
    if record is not None:
        env["KYVVU_CLAUDE_GENERATION"] = record["generation"]
    env["KV_FAIL_MODE"] = cfg.fail_mode
    if not cfg.effective_policy_file:
        # The resident runner fetches policies and exports traces using the
        # same platform client. Credentials never appear in the child argv.
        env["KV_AGENT_KEY"] = cfg.agent_key
        if cfg.api_key:
            env["KV_API_KEY"] = cfg.api_key
        else:
            env.pop("KV_API_KEY", None)
        env["KV_API_URL"] = cfg.api_url
    # The serve owns the export: point its runner at the configured trace
    # sink and format (an explicit KV_* in the hook's own environment would
    # otherwise win over the config). ``cfg.effective_log_location`` is the
    # same resolution the hook's flush used; "none"/"off" stays off.
    sink = cfg.effective_log_location
    if sink is None:
        env["KV_LOG_LOCATION"] = "none"
    else:
        env["KV_LOG_LOCATION"] = sink
    env["KV_LOG_FORMAT"] = cfg.log_format
    # The mapper's literal tool registry supplies identity across the socket;
    # runtime hook input cannot establish trusted names on the server.
    from kyvvu_claude.agent import declared_tools

    env["KV_DECLARED_TOOLS"] = ",".join(declared_tools(cfg))
    # Never inherit KYVVU_CLAUDE_SERVICE: that marker selects the *resident*
    # sidecar from ``kyvvu-serve`` (kyvvu_engine.serve), and this is the
    # per-session server. A hook running inside the resident sidecar carries
    # it; passing it on would start a second sidecar here instead.
    env.pop("KYVVU_CLAUDE_SERVICE", None)
    # Platform metering stays per session: the serve's engine settings read
    # the instance id from the environment, and this session's serve is the
    # session's one metering window.
    env["KV_INSTANCE_ID"] = serve_settings.session_instance_id(session_id)
    # The serve must honour a fetched answer for exactly the window the hook
    # reports to the platform and enforces on its own reads
    # (``serve_settings.POLICY_TTL_SECONDS``). Left to the engine's 300 s default,
    # the serve's disk-source runner re-reads the cache at its TTL boundary and
    # the last recorded failure makes it fail closed on an answer the hook is
    # still honouring -- a deny the metering contract says must be an allow.
    env["KV_POLICY_TTL_SECONDS"] = str(serve_settings.POLICY_TTL_SECONDS)
    env["KV_POLICY_CACHE_MAX_AGE_SECONDS"] = str(serve_settings.POLICY_TTL_SECONDS)
    # The serve is spawned through the double-fork launcher, not directly:
    # orphaned to init, it is reaped there when it exits, so a session that
    # outlives the hook (an idle exit with no SessionEnd) leaves no zombie in
    # this process to answer ``os.kill(pid, 0)`` as if it were still running.
    # The launcher is spawned with ``Popen`` -- thread-safe where an
    # ``os.fork`` here would not be -- and the launcher writes the serve's pid
    # once the grandchild exists.
    paths.pid.unlink(missing_ok=True)
    launcher_argv: list[str] = [
        sys.executable,
        "-I",  # the working directory is the project: without this, its tempfile.py would run
        "-c",
        _LAUNCHER,
        str(paths.pid),
        str(paths.log),
        *argv,
    ]
    process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell, no user string
        launcher_argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        close_fds=True,
        # Everything the launcher and the serve create -- the pid file, the
        # serve log, the --local trace, the export state -- is private to the
        # user, whatever umask the hook inherited from Claude Code.
        umask=0o077,
    )
    # The launcher exits as soon as it has reaped its one child; the serve it
    # leaves is not this process's child, so there is nothing to reap here.
    rc = process.wait()
    if rc != 0:
        raise StartRefused(
            f"kyvvu-serve could not be started (launcher exited {rc}); "
            f"see {paths.log}"
        )
    pid = _read_spawned_pid(paths.pid)
    return pid


def _await_readiness(paths: _Paths, deadline_seconds: float) -> None:
    """Return once the spawned serve answers ``health()``; refuse at the deadline."""
    client = _client(paths)
    deadline = time.monotonic() + deadline_seconds
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            client.health(timeout=1.0)
            return
        except serve_client.ServeUnreachable as exc:
            last = exc
            time.sleep(0.05)
        except Exception as exc:
            raise StartRefused(f"{type(exc).__name__}: {exc}; see {paths.log}") from exc
    raise StartRefused(
        f"the session's kyvvu-serve was not ready after "
        f"{deadline_seconds:.0f}s ({type(last).__name__}: {last}); see {paths.log}"
    )


def _terminate(pid: int, identity: dict[str, object] | None = None) -> None:
    """Signal only the exact boot/start identity captured by this generation."""
    if identity is None or identity.get('pid') != pid:
        return
    if not lifecycle.matches(identity):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + _STOP_SECONDS
    while time.monotonic() < deadline and lifecycle.matches(identity):
        time.sleep(0.05)
    if lifecycle.matches(identity):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _lost(paths: _Paths, record: dict[str, object]) -> StartRefused:
    if record['state'] == 'stopped-clean':
        reason = f"governance ended for session {record['session_id']}: clean serve stop had history"
    else:
        reason = f"session {record['session_id']}: lost {record.get('reason', 'kyvvu-serve is gone')}"
    return StartRefused(
        f"{reason} (generation {record['generation']}, lost at {record.get('lost_at', record.get('stopped_at'))}); "
        f"start a new Claude session for governed work; see {paths.log}"
    )


def cannot_restart(record: dict[str, Any]) -> bool:
    return record['state'] == 'lost' or (record['state'] == 'stopped-clean' and record.get('empty') is not True)



def ensure_started(session_id: str, cfg: config_mod.Config, config_dir: Path) -> serve_client.ServeClient:
    """One owner per spawn; a lost session never gets a replacement runner."""
    paths = _paths(config_dir, session_id)
    deadline = time.monotonic() + _CLAIM_WAIT_SECONDS
    while True:
        with session_mod._FileLock(paths.lock):
            record = lifecycle.checked(paths.lifecycle)
            if record is None and (paths.token.exists() or session_mod._session_path(session_id, config_dir).exists()):
                record = dict(session_id=session_id, state='lost', generation='legacy-unverified',
                              lost_at=lifecycle.now())
                lifecycle.write(paths.lifecycle, record)
            if record and cannot_restart(record):
                raise _lost(paths, record)
            if record and record['state'] == 'running':
                return _client(paths)
            # The old launcher still owns socket cleanup until its process exits.
            clean_and_exited = (record is not None and record['state'] == 'stopped-clean'
                                and not lifecycle.matches(record.get('process')))
            if not record or clean_and_exited:
                _spawn_probe(cfg)
                from kyvvu_claude.sidecar import _AF_UNIX_PATH_MAX

                if len(str(paths.socket).encode()) >= _AF_UNIX_PATH_MAX:
                    raise StartRefused(f'serve socket path is too long for AF_UNIX: {paths.socket}')
                generation, owner = secrets.token_hex(16), secrets.token_hex(16)
                record = dict(session_id=session_id, state='starting', generation=generation,
                              owner=owner, claimant=lifecycle.process_identity(os.getpid()),
                              process=None)
                lifecycle.write(paths.lifecycle, record)
                _remove_files(paths, generation, owner)
                secure_dir(paths.socket.parent)
                secure_write(paths.token, secrets.token_urlsafe(32))
                lifecycle.write(paths.claim, dict(generation=generation, owner=owner))
                break
        if time.monotonic() >= deadline:
            raise StartRefused(f'session serve is starting or finishing shutdown; see {paths.log}')
        time.sleep(0.05)
    return _spawn_and_await(session_id, cfg, config_dir, generation, owner)


def reuse(session_id: str, config_dir: Path) -> serve_client.ServeClient:
    """Reuse a running generation. Mid-session installation waits for SessionStart."""
    paths = _paths(config_dir, session_id)
    _await_claim_released(paths)
    with session_mod._FileLock(paths.lock):
        record = lifecycle.checked(paths.lifecycle)
        if record and cannot_restart(record):
            raise _lost(paths, record)
        if record and record['state'] == 'running':
            return _client(paths)
    raise StartRefused(f"the session's kyvvu-serve is not running (only SessionStart starts one); see {paths.log}")


def _await_claim_released(paths: _Paths) -> bool:
    deadline = time.monotonic() + _CLAIM_WAIT_SECONDS
    while paths.claim.exists():
        record = lifecycle.read(paths.lifecycle)
        if record and not lifecycle.matches(record.get('claimant')):
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _release_claim(paths: _Paths, generation: str, owner: str) -> None:
    """Caller holds the lifecycle lock; stale writers cannot unlink a successor."""
    claim = lifecycle.read(paths.claim)
    if claim and claim.get('generation') == generation and claim.get('owner') == owner:
        paths.claim.unlink(missing_ok=True)


def _spawn_and_await(session_id: str, cfg: config_mod.Config, config_dir: Path,
                     generation: str, owner: str) -> serve_client.ServeClient:
    paths = _paths(config_dir, session_id)
    try:
        with session_mod._FileLock(paths.lock):
            record = lifecycle.read(paths.lifecycle)
            if record is None or record['generation'] != generation or record['owner'] != owner:
                raise StartRefused(f'serve claim ownership changed; see {paths.log}')
            pid = _spawn(cfg, paths, session_id, config_dir)
            record['process'] = lifecycle.process_identity(pid)
            if record['process'] is None:
                raise StartRefused(f'cannot verify spawned serve identity; see {paths.log}')
            lifecycle.write(paths.lifecycle, record)
        _await_readiness(paths, READINESS_SECONDS)
        with session_mod._FileLock(paths.lock):
            record = lifecycle.read(paths.lifecycle)
            if record and record['generation'] == generation and record['owner'] == owner:
                if record['state'] == 'starting':
                    record['state'] = 'running'
                    lifecycle.write(paths.lifecycle, record)
                _release_claim(paths, generation, owner)
    except Exception as exc:
        with session_mod._FileLock(paths.lock):
            record = lifecycle.read(paths.lifecycle)
            if record and record['generation'] == generation and record['owner'] == owner:
                if record.get('process'):
                    _terminate(int(record['process']['pid']), record['process'])
                record.update(state='lost', lost_at=lifecycle.now())
                lifecycle.write(paths.lifecycle, record)
                _release_claim(paths, generation, owner)
        raise StartRefused(f'could not start the session kyvvu-serve ({exc}); see {paths.log}') from exc
    return _client(paths)


def stop(session_id: str, config_dir: Path, *, task_id: str | None, agent_id: str) -> None:
    paths = _paths(config_dir, session_id)
    _await_claim_released(paths)
    with session_mod._FileLock(paths.lock):
        record = lifecycle.checked(paths.lifecycle)
    if record is None or record['state'] not in {'running', 'starting'}:
        return
    # Let the lifespan decide restart eligibility before runner.stop(). The
    # SessionEnd endpoint has already recorded/settled its own boundary.
    identity = record.get('process')
    if identity:
        _terminate(identity['pid'], identity)
