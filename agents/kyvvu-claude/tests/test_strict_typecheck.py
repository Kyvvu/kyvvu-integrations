"""The Claude strict type gate checks only the Claude integration."""

from __future__ import annotations

import os

import shutil
import subprocess
from pathlib import Path

CLAUDE_ROOT = Path(__file__).resolve().parents[1]


def test_strict_mypy_of_claude_passes_with_a_cold_cache() -> None:
    """A cold cache resolves the integration and engine types without the CLI."""
    result = subprocess.run(  # noqa: S603 - resolved executable; fixed arguments, no shell
        [
            os.environ.get("UV") or shutil.which("uv") or "uv",
            "run",
            "--no-sync",
            "mypy",
            "--strict",
            "--no-incremental",
            "--cache-dir=/dev/null",
            "kyvvu_claude/",
        ],
        cwd=CLAUDE_ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stdout + result.stderr
