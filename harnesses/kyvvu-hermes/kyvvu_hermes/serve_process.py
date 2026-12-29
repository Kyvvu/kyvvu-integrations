"""The sidecar process: paths, the ``kyvvu-serve`` command line, and stopping it."""
from __future__ import annotations

import os
import secrets
import shutil
import signal
import sys
import time
from pathlib import Path

from kyvvu_hermes import bundled_manifest_path
from kyvvu_hermes.config import Config, secure_dir, secure_write

EXTENSION = "kyvvu_hermes.serve_events:install"


def plugin_dir(directory: Path) -> Path:
    """What setup writes for the Hermes plugin, kept apart from the API key and the manifest."""
    return directory / "plugin"


def run_dir(directory: Path) -> Path:
    """What the plugin and the sidecar write while they run; everything else can be read-only."""
    return directory / "run"


def socket_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.sock"


def token_path(directory: Path) -> Path:
    return plugin_dir(directory) / "serve.token"


def pid_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.pid"


def log_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.log"


def ensure_token(directory: Path) -> Path:
    """Create the per-install token the private socket requires, once."""
    path = token_path(directory)
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        secure_write(path, secrets.token_urlsafe(32) + "\n")
    return path


def serve_executable() -> str:
    beside = Path(sys.executable).with_name("kyvvu-serve")
    found = str(beside) if beside.exists() else shutil.which("kyvvu-serve")
    if not found:
        raise FileNotFoundError("the kyvvu-serve command of kyvvu-engine[serve] is not installed")
    return found


def policy_file(config: Config) -> str:
    """Local mode uses the configured manifest, or the packaged example."""
    return config.policy_file or str(bundled_manifest_path())


def serve_command(config: Config, directory: Path, *, foreground: bool = False) -> tuple[list[str], dict[str, str]]:
    """The ``kyvvu-serve`` argv and environment for this configuration.

    The API key travels in the environment, never on the command line. A
    foreground sidecar is supervised by whoever started it and never exits
    because it is idle.
    """
    idle = max(60, int(config.session_idle_seconds))
    argv = [
        serve_executable(), "--uds", str(socket_path(directory)), "--token-file", str(token_path(directory)),
        "--extension", EXTENSION, "--idle-exit", "0" if foreground else str(idle),
    ]
    env = {key: value for key, value in os.environ.items() if not key.startswith("KV_")}
    env["KYVVU_HERMES_CONFIG_DIR"] = str(directory)
    env["KV_ENVIRONMENT"] = config.environment
    env["KV_TASK_MAX_AGE_SECONDS"] = str(idle)
    if config.local:
        argv += ["--policy-file", policy_file(config)]
        env["KV_LOG_LOCATION"] = config.log_location or "none"
    else:
        # A newly registered agent has no manifest assigned yet; the sidecar
        # still starts so that its steps reach the platform.
        argv += ["--allow-ungoverned"]
        env.update(KV_API_URL=config.api_url, KV_API_KEY=config.api_key, KV_AGENT_KEY=config.agent_key)
        env["KV_LOG_PAYLOADS"] = "full" if config.log_full_content else "metadata_only"
        if config.log_location:
            env["KV_LOG_LOCATION"] = config.log_location
    return argv, env


def run(config: Config, directory: Path, *, foreground: bool = False) -> None:
    """Replace this process with ``kyvvu-serve``.

    Unless ``foreground``, the server first detaches from the process that
    started it (the Hermes plugin), so it outlives Hermes and is never left
    behind as a zombie of it.
    """
    secure_dir(run_dir(directory))
    ensure_token(directory)
    argv, env = serve_command(config, directory, foreground=foreground)
    if not foreground:
        if os.fork() > 0:
            os._exit(0)
        os.setsid()
    secure_write(pid_path(directory), f"{os.getpid()}\n")
    os.execve(argv[0], argv, env)  # noqa: S606 - argv built from the saved configuration, no shell


def running_pid(directory: Path) -> int | None:
    try:
        pid = int(pid_path(directory).read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return None
    return pid if socket_path(directory).exists() else None


def outdated(directory: Path) -> bool:
    """Whether the configuration was changed after the running sidecar read it."""
    try:
        return (directory / "config.json").stat().st_mtime > pid_path(directory).stat().st_mtime
    except OSError:
        return False


def stop(directory: Path, timeout: float = 10.0) -> bool:
    """Ask a running sidecar to stop and wait for it. True if one was stopped."""
    pid = running_pid(directory)
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.05)
    pid_path(directory).unlink(missing_ok=True)
    return True
