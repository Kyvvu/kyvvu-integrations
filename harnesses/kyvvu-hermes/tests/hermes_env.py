"""Find or build the Hermes Agent environment the real-host tests run on."""
from __future__ import annotations

import fcntl
import os
import shutil
import signal
import subprocess
from pathlib import Path

REPOSITORY = "https://github.com/NousResearch/hermes-agent.git"
HERMES_VERSION = "1.0.8"
HERMES_COMMIT = "a6a705983d77be85fa50121eb5f7768f4f6c321d"  # tag v1.0.8
COMMAND_SECONDS = 240
ATTEMPTS = 3


def _run(command: list[str], cwd: Path) -> None:
    """Run a build command, and again when it fails or stalls on the network."""
    error = ""
    for _attempt in range(ATTEMPTS):
        process = subprocess.Popen(
            command, cwd=cwd, text=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True,
            env={**os.environ, "GIT_LFS_SKIP_SMUDGE": "1"},
        )
        try:
            _, error = process.communicate(timeout=COMMAND_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)  # git and uv start children that hold the pipe
            process.communicate()
            error = f"no result within {COMMAND_SECONDS} seconds"
        else:
            if process.returncode == 0:
                return
    raise RuntimeError(f"{' '.join(command[:4])} failed {ATTEMPTS} times: {error[-2000:]}")


def resolve_hermes_python() -> str:
    """A Python interpreter with Hermes Agent installed.

    ``KYVVU_HERMES_TEST_PYTHON`` names an existing one. Otherwise an
    environment with the tested release is built once and reused. Hermes 1.x is
    not on PyPI and refuses to be built as a wheel, so this checks out the
    tagged commit and installs it in place. Building needs network access;
    failing to do so fails the test.
    """
    explicit = os.environ.get("KYVVU_HERMES_TEST_PYTHON")
    if explicit:
        return explicit
    root = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kyvvu-hermes-tests"
    target = root / f"hermes-agent-{HERMES_VERSION}-{HERMES_COMMIT[:12]}"
    python, ready = target / "venv" / "bin" / "python", target / "ready"
    root.mkdir(parents=True, exist_ok=True)
    with open(root / "build.lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not ready.exists():
            uv = os.environ.get("UV") or shutil.which("uv")
            if not uv:
                raise RuntimeError("uv is required to build the Hermes test environment")
            shutil.rmtree(target, ignore_errors=True)
            source = target / "source"
            source.mkdir(parents=True)
            for command in (
                ["git", "init", "--quiet"],
                ["git", "fetch", "--quiet", "--depth", "1", REPOSITORY, HERMES_COMMIT],
                ["git", "checkout", "--quiet", "FETCH_HEAD"],
                [uv, "venv", "--clear", "--python", "3.14", str(target / "venv")],
                [uv, "pip", "install", "--python", str(python), "--editable", str(source)],
            ):
                _run(command, source)
            ready.touch()
    return str(python)
