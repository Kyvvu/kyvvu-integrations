"""The one ``kyvvu-serve`` process a Claude session owns.

The per-session design specifies that ``kyvvu-serve``
owns the one long-lived engine runner for a Claude session -- one process
**per session/conversation**, not a per-user service. ``SessionStart`` spawns
it (or reuses the live one a previous start left), and ``SessionEnd`` ends the
task and stops it; ``--idle-exit`` reaps one whose session died without ever
sending ``SessionEnd``. ``kyvvu-serve`` stays framework-agnostic: the policy
source reaches it as plain flags out of the kyvvu-claude config
(``--policy-file`` for ``--local``, otherwise ``--api-url`` and
``--agent-key`` as flags with the API key in the child's environment alone --
never its argv, where every local user could read it).

Per-session files live under the secure state dir::

    <config_dir>/serve/<digest>.t     the bearer token, mode 0600
    <config_dir>/serve/<digest>.p     the spawned pid
    <config_dir>/serve/<digest>.s     the start claim, held from the
                                      decision to spawn until the serve
                                      answers (or the start is refused)
    <config_dir>/serve/<digest>.log   the child's stderr/stdout, named in
                                      the fail_mode verdict when it will
                                      not start

and the socket the hooks call lives under the per-user runtime dir::

    $XDG_RUNTIME_DIR/kyvvu-claude/serve/<install+session digest>.sock

The digest names the session without persisting its id (a session id also
names a local transcript). The socket is the one file that cannot live under
the state dir: the kernel caps an AF_UNIX path at ~104 bytes
(``_AF_UNIX_PATH_MAX``), and the state dir's depth is the user's -- a home a
few characters deeper than usual pushed ``<config_dir>/serve/...`` over the
cap, the spawn was refused, and the session ran ungoverned under
``fail_mode=open``. The runtime dir is the per-user, mode-0700 tmpfs the OS
provides for exactly this (a private socket whose path must be short); the
hook and its serve are one user's processes on one host, so both resolve the
same directory. ``secure_tree`` refuses sockets it does not ship itself, so
the state-dir files keep their own directory beneath it.

A start is idempotent and serialized on the session lock: the decision --
reuse a live serve, or sweep its files for a fresh spawn -- is taken there so
concurrent ``SessionStart`` events for one session start exactly one process.
The spawn itself, and the readiness wait on it, happen **after the lock is
released** (``ensure_started``), for the same reason ``rotate_session_txn``
exports after release: a serve that will not come up must not hold the session
lock -- and every hook queued on it -- for its whole readiness budget. The
claim file the locked half leaves behind is what keeps a second
``SessionStart`` from double-spawning in that window.

Every failure of the spawn -- a missing console script, an AF_UNIX path over
the kernel's ~104-byte cap, a serve that never answers -- is returned as
:class:`StartRefused`; mapping it to the configured ``fail_mode`` is the
caller's decision.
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

from kyvvu_claude import config as config_mod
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

#: How long a start yields to a concurrent start's claim before treating the
#: claim as abandoned (a start that crashed mid-spawn): the claimant's own
#: pid wait plus its readiness wait, each bounded by the readiness budget.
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


def _digest(session_id: str) -> str:
    """The session's file-stem: its id hashed, so no session id is persisted.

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
    )


def _client(paths: _Paths) -> serve_client.ServeClient:
    return serve_client.ServeClient(paths.socket, paths.token)


def _pid_alive(pid: int) -> bool:
    """Whether *pid* names a running process.

    The serve is spawned detached and orphaned (see ``_spawn``), so it is a
    child of init rather than of this process: when it exits, init reaps it
    and signal 0 then reports it gone -- no zombie here to read as alive.
    A pid this process does not own is probed by signal.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, just not ours
    return True


def _read_pid(paths: _Paths) -> int | None:
    """The live pid the session's ``.pid`` file names, or ``None``.

    ``None`` covers the whole "no usable serve" space the same way: the file
    was never written, it does not parse, or the process it names is gone.
    """
    try:
        pid = int(paths.pid.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_alive(pid) else None


def _remove_files(paths: _Paths, *, session_ended: bool = False) -> None:
    """Remove the session's serve process files; each may already be gone.

    A stale socket inode is removed so a fresh spawn can bind the path. The
    token and the log outlive a *failed* start and are removed only when the
    session ends: the log because the refusal names it, the token because it
    is what marks the session as served (``session_handlers._served_session_active``),
    so its tool calls take the serve's ``fail_mode`` verdict rather than
    falling back to a hook-side evaluation.
    """
    names = [paths.socket, paths.pid, paths.claim]
    if session_ended:
        names += [paths.token, paths.log]
    for path in names:
        try:
            path.unlink()
        except OSError:  # gone already, or a later step fails as honestly
            pass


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
#: ``python -c _LAUNCHER <pid_file> <log> <argv...>`` in a fresh interpreter
#: (single-threaded, so its ``os.fork`` is safe). The child forks the serve
#: and exits, so the serve is a grandchild the launcher never owns; orphaned,
#: it is reparented to init, which reaps it when it exits. That matters for
#: the hooks' caller: a serve that stayed this process's child would linger as
#: a zombie after ``--idle-exit`` and answer ``os.kill(pid, 0)`` forever, and
#: the SessionEnd/idle polls would read a stopped serve as running.
_LAUNCHER = """
import os, sys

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
with open(pid_file, "w") as f:
    f.write(str(os.getpid()))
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


def _terminate(pid: int) -> None:
    """SIGTERM *pid* and wait a bounded time, escalating to SIGKILL.

    The serve flushes its runner through the lifespan teardown on SIGTERM; the
    wait bound sits just above the engine's bounded exit flush, and a serve
    that still has not exited is killed rather than waited on forever.
    """
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + _STOP_SECONDS
    while time.monotonic() < deadline and _pid_alive(pid):
        time.sleep(0.05)
    if _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def ensure_started(
    session_id: str,
    cfg: config_mod.Config,
    config_dir: Path,
) -> serve_client.ServeClient:
    """Start the session's ``kyvvu-serve`` if needed and return its client.

    Idempotent: two SessionStarts for one session -- concurrent, a
    ``resume``, a ``/clear`` -- share exactly one process. The *decision* is
    taken under the session lock (``_claim_start``): a live pid whose
    ``health()`` answers is reused; anything else is swept, leaving the
    claim that serializes a concurrent start. The *spawn* and the readiness
    wait then run unlocked, so a serve that will not come up costs only this
    hook its readiness budget -- not every hook queued on the session lock.

    Args:
        session_id: The Claude Code session id, already validated by the hook
            dispatcher.
        cfg: The current configuration; the policy source comes from it.
        config_dir: The config directory (its ``serve/`` child holds the files).

    Returns:
        The client for the session's live serve.

    Raises:
        StartRefused: The spawn failed or the serve never answered; the
            message names the serve log. Mapping this to the configured
            ``fail_mode`` is the caller's decision.
    """
    existing = _claim_start(session_id, cfg, config_dir)
    if existing is not None:
        return existing
    return _spawn_and_await(session_id, cfg, config_dir)


def reuse(session_id: str, config_dir: Path) -> serve_client.ServeClient:
    """Return the client of the session's live serve; never start one.

    Starting a serve is SessionStart's (:func:`ensure_started`). A tool hook
    only reuses: it yields to a start in flight, then takes the serve that
    answers, and a session with none is refused -- the caller's fail_mode
    verdict.

    Raises:
        StartRefused: No serve of the session answers; the message names the
            serve log.
    """
    paths = _paths(config_dir, session_id)
    client = _await_claimed_spawn(paths)
    if client is None:
        raise StartRefused(
            f"the session's kyvvu-serve is not running (only SessionStart "
            f"starts one); see {paths.log}"
        )
    return client


def _claim_start(
    session_id: str, cfg: config_mod.Config, config_dir: Path
) -> serve_client.ServeClient | None:
    """Decide, under the session lock: reuse the live serve, or sweep to spawn.

    Returns the client of a serve already up (a ``resume``/duplicate
    SessionStart, or one a concurrent start spawned), or ``None`` after
    sweeping the session's serve files and leaving the
    claim that tells a concurrent start a spawn is already in flight. The
    spawn itself is *not* done here: a network wait must not hold this lock.
    """
    # The session's own lock serializes the claim against a concurrent
    # start, but this is not a mutate_session: that helper CREATES a state
    # file when none exists, and a file created here -- before SessionStart's
    # rotate transaction reads it -- looks like a session to resume, so the
    # fresh task the rotate installs is discarded and never opened on the
    # serve its hooks then evaluate against.
    with session_mod._FileLock(session_mod._lock_path(session_id, config_dir)):
        paths = _paths(config_dir, session_id)
        if paths.claim.exists():
            # A concurrent start is spawning this session's serve right now:
            # its claim is the only thing between this hook and a second
            # process. Yield to it; a claim that never resolves (its start
            # crashed) or resolves to no serve falls through to a fresh spawn.
            claimed = _await_claimed_spawn(paths)
            if claimed is not None:
                return claimed
        pid = _read_pid(paths)
        if pid is not None:
            try:
                client = _client(paths)
                client.health(timeout=1.0)
            except Exception:
                client = None
            if client is not None:
                return client
            # A live pid that will not answer is a wedged serve; it goes
            # before a fresh one starts, so one session never has two. A live
            # serve is never swept on age: reusing it must not kill and rebind
            # the socket a concurrent hook is holding a client for.
            _terminate(pid)
        _sweep_for_spawn(paths, cfg)
    return None


def _await_claim_released(paths: _Paths) -> bool:
    """Wait, bounded, for a concurrent start's claim to go; ``False`` on timeout.

    The claimant removes its claim once its serve answers or its start is
    refused. A start that crashed between claiming and releasing is
    indistinguishable from a slow one; the bound turns it into an abandoned
    claim rather than a hang.
    """
    deadline = time.monotonic() + _CLAIM_WAIT_SECONDS
    while paths.claim.exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _await_claimed_spawn(paths: _Paths) -> serve_client.ServeClient | None:
    """Yield to a concurrent start's spawn; return its serve's client, or ``None``.

    ``None`` means the claimed start ended without a serve that answers (it
    was refused, or it never released its claim), so this hook falls through
    to sweep and spawn its own.
    """
    if not _await_claim_released(paths) or _read_pid(paths) is None:
        return None
    client = _client(paths)
    try:
        client.health(timeout=1.0)
    except Exception:
        return None
    return client


def _sweep_for_spawn(paths: _Paths, cfg: config_mod.Config) -> None:
    """Sweep the session's serve files and leave the in-flight claim.

    Runs under the session lock: the sweep and the claim are one critical
    section, so a concurrent start either reuses a live serve or sees the
    claim -- never both spawning. The probe runs here, before the claim is
    left, so a start that can never succeed refuses without claiming.
    """
    _remove_files(paths)
    # The token first: from here on the session is served, and a refusal
    # below leaves it so the session's tool calls get the fail_mode verdict.
    secure_write(paths.token, secrets.token_urlsafe(32))
    # AF_UNIX caps ``sun_path`` (~104 bytes); a long state dir overruns it and
    # bind() in the child fails with an opaque OSError that would read as a
    # serve that never answers. Refuse with a clear error now (fail_mode
    # verdict). Imported lazily: this module is imported by ``hooks``, so an
    # eager import here would close an import cycle.
    from kyvvu_claude.sidecar import _AF_UNIX_PATH_MAX

    if len(str(paths.socket).encode("utf-8")) >= _AF_UNIX_PATH_MAX:
        raise StartRefused(
            f"the session's serve socket path is too long for AF_UNIX "
            f"(>= {_AF_UNIX_PATH_MAX} bytes): {paths.socket}"
        )
    _spawn_probe(cfg)
    secure_dir(paths.socket.parent)
    # The claim: this start is spawning. It is its own file, not the pid
    # file, because the grandchild writes its pid before it answers, and a
    # concurrent start must not read a serve still binding as a wedged one
    # and terminate it. ``_spawn_and_await`` releases it either way.
    secure_write(paths.claim, "")


def _spawn_and_await(
    session_id: str, cfg: config_mod.Config, config_dir: Path
) -> serve_client.ServeClient:
    """Spawn the claimed serve and wait on it, with the session lock released.

    The claim this start left under the lock (``_sweep_for_spawn``) is what
    keeps a concurrent SessionStart to one process while the spawn and the
    readiness wait run unlocked. A refusal sweeps the session's serve files
    -- including the claim -- so a later start is not held off by a dead
    claim.
    """
    paths = _paths(config_dir, session_id)
    try:
        _spawn(cfg, paths, session_id, config_dir)
        _await_readiness(paths, READINESS_SECONDS)
        paths.claim.unlink(missing_ok=True)
    except StartRefused:
        _reap_and_sweep(paths)
        raise
    except Exception as exc:
        _reap_and_sweep(paths)
        raise StartRefused(
            f"could not start the session's kyvvu-serve "
            f"({type(exc).__name__}: {exc}); see {paths.log}"
        ) from exc
    return _client(paths)


def _reap_and_sweep(paths: _Paths) -> None:
    """Best-effort reaping of a failed spawn, then sweep its files.

    A serve that never answered readiness may still have come up far enough
    to hold a process; kill the pid the file names (the grandchild wrote it
    even when its later startup failed) before sweeping, so a refused start
    does not leak a serve. The token and log are kept (``_remove_files``).
    """
    pid = _read_pid(paths)
    if pid is not None:
        _terminate(pid)
    _remove_files(paths)


def stop(session_id: str, config_dir: Path, *, task_id: str | None, agent_id: str) -> None:
    """End the session's task on its serve, then stop the process and its files.

    A missing or dead serve is not an error: the session may never have
    started one, and reaping an orphan is ``--idle-exit``'s job. An end_task
    the serve refuses is logged and stopping still proceeds -- a SessionEnd
    must never fail on the process it came to reap.

    Args:
        session_id: The Claude Code session id.
        config_dir: The config directory.
        task_id: The session's task, when its state named one. ``None`` means
            no task was ever started, and only the process is reaped.
        agent_id: The agent the task's steps were recorded under.
    """
    paths = _paths(config_dir, session_id)
    # A SessionEnd that lands while this session's SessionStart is still
    # spawning waits for the serve to exist, then ends its task and stops it:
    # reaping only the files while the spawn finished would orphan a live
    # serve.
    _await_claim_released(paths)
    pid = _read_pid(paths)
    if task_id is not None and pid is not None:
        try:
            _client(paths).end_task(task_id, agent_id, timeout=2.0)
        except serve_client.ServeError as exc:
            print(f"[kyvvu] could not end the session's task on its serve: {exc}", file=sys.stderr)
    if pid is not None:
        _terminate(pid)
    _remove_files(paths, session_ended=True)
