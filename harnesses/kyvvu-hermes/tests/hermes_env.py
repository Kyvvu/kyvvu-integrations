"""Find or build the Hermes Agent environment the real-host tests run on."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HERMES_VERSION = os.environ.get("KYVVU_HERMES_TEST_VERSION", "0.19.0")


def resolve_hermes_python() -> str:
    """A Python interpreter with Hermes Agent installed.

    ``KYVVU_HERMES_TEST_PYTHON`` names an existing one. Otherwise an
    environment with the tested release is built once with uv and reused.
    Building it needs network access; failing to do so fails the test.
    """
    explicit = os.environ.get("KYVVU_HERMES_TEST_PYTHON")
    if explicit:
        return explicit
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kyvvu-hermes-tests"
    venv = cache / f"hermes-agent-{HERMES_VERSION}"
    python = venv / "bin" / "python"
    if not (venv / "bin" / "hermes").exists():
        uv = os.environ.get("UV") or shutil.which("uv")
        if not uv:
            raise RuntimeError("uv is required to build the Hermes test environment")
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run([uv, "venv", "--python", "3.13", str(venv)], check=True, capture_output=True)
        subprocess.run(
            [uv, "pip", "install", "--python", str(python), f"hermes-agent=={HERMES_VERSION}"],
            check=True, capture_output=True,
        )
    return str(python)
