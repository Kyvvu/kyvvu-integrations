"""The Kyvvu process on the machine of a conversation: its command line and its files."""
from __future__ import annotations

import os
import secrets
import shutil
import signal
import sys
import time
from pathlib import Path

from kyvvu_claude_desktop import log_only_path
from kyvvu_claude_desktop.config import Config, secure_dir, secure_write

EXTENSION = "kyvvu_claude_desktop.serve_events:install"


def run_dir(directory: Path) -> Path:
    return directory / "run"


def socket_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.sock"


def token_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.token"


def pid_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.pid"


def undelivered_path(directory: Path) -> Path:
    """How many reports of this machine did not reach the platform."""
    return run_dir(directory) / "undelivered"


def undelivered(directory: Path) -> int:
    try:
        return int(undelivered_path(directory).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0


def add_undelivered(directory: Path, count: int) -> None:
    secure_write(undelivered_path(directory), f"{undelivered(directory) + count}\n")


def log_path(directory: Path) -> Path:
    return run_dir(directory) / "serve.log"


def serve_executable() -> str:
    beside = Path(sys.executable).with_name("kyvvu-serve")
    found = str(beside) if beside.exists() else shutil.which("kyvvu-serve")
    if not found:
        raise FileNotFoundError("the kyvvu-serve command of kyvvu-engine[serve] is not installed")
    return found


def serve_command(config: Config, directory: Path) -> tuple[list[str], dict[str, str]]:
    """The ``kyvvu-serve`` argv and environment for this configuration.

    The API key travels in the environment, never on the command line. Whether
    the content of steps is sent is a setting of the agent on the platform.
    """
    idle = max(60, int(config.idle_seconds))
    argv = [
        serve_executable(), "--uds", str(socket_path(directory)), "--token-file", str(token_path(directory)),
        "--extension", EXTENSION, "--idle-exit", str(idle),
        "--allow-ungoverned",  # without a manifest the process still starts, so that the steps are logged
    ]
    env = {key: value for key, value in os.environ.items() if not key.startswith("KV_")}
    env.update(KYVVU_CLAUDE_DESKTOP_DIR=str(directory), KV_ENVIRONMENT=config.environment,
               KV_POLICY_FAIL_MODE=config.fail_mode, KV_TASK_MAX_AGE_SECONDS=str(idle))
    if config.local:
        argv += ["--policy-file", config.policy_file or str(log_only_path())]
        env["KV_LOG_LOCATION"] = config.log_location or str(directory / "trace.jsonl")
    else:
        env.update(KV_API_URL=config.api_url, KV_API_KEY=config.api_key, KV_AGENT_KEY=config.agent_key)
        if config.log_location:
            env["KV_LOG_LOCATION"] = config.log_location
    return argv, env


def run(config: Config, directory: Path) -> None:
    """Replace this process with ``kyvvu-serve``."""
    secure_dir(run_dir(directory))
    secure_write(token_path(directory), secrets.token_urlsafe(32) + "\n")
    secure_write(pid_path(directory), f"{os.getpid()}\n")
    argv, env = serve_command(config, directory)
    os.execve(argv[0], argv, env)  # noqa: S606 - argv built from the saved configuration, no shell


def running_pid(directory: Path) -> int | None:
    try:
        pid = int(pid_path(directory).read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return None
    return pid if socket_path(directory).exists() else None


def stop(directory: Path, timeout: float = 10.0) -> bool:
    """Ask the running process to stop, which sends open tasks. True if one was stopped."""
    pid = running_pid(directory)
    if pid is None:
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and running_pid(directory) is not None:
        time.sleep(0.05)
    pid_path(directory).unlink(missing_ok=True)
    return True
