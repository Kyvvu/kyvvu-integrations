"""The installed Hermes Agent version, and whether this package supports it."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

SUPPORTED = ((1, 0, 7), (1, 2, 0))  # from, up to and not including; also in integration.yaml
SUPPORTED_TEXT = "1.0.7 up to and including 1.1"


def installed(home: Path) -> str:
    """The version that ``hermes --version`` reports, or an empty string when it cannot be read."""
    try:
        done = subprocess.run(
            ["hermes", "--version"], capture_output=True, text=True, timeout=30,  # noqa: S607 - the user's own Hermes
            env={**os.environ, "HERMES_HOME": str(home)}, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r"Hermes Agent v(\d+\.\d+\.\d+)", done.stdout)
    return found[1] if found else ""


def warning(version: str) -> str:
    """What to tell the user about this version; empty when it is supported."""
    if not version:
        return ("could not read the version of Hermes: `hermes --version` gave no answer. "
                f"kyvvu-hermes supports Hermes Agent {SUPPORTED_TEXT}.")
    if SUPPORTED[0] <= tuple(int(part) for part in version.split(".")) < SUPPORTED[1]:
        return ""
    return (f"kyvvu-hermes is not tested with Hermes Agent {version} and may not check its tool calls. "
            f"It supports {SUPPORTED_TEXT}.")
