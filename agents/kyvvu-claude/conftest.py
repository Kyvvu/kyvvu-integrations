"""Pytest configuration for the kyvvu-claude suite.

``tmp_path`` lives under a per-run root named for the full test id, and a
Unix socket bound beneath it -- the per-session ``kyvvu-serve`` socket under
``<config_dir>/serve/`` -- overruns the ~104-byte AF_UNIX cap on any run whose
test id is more than a few characters long. Root the basetemp at a short
path so an integration test spawning a real server is not hostage to how it
is named; per-test directories and numbering stay pytest's own. The shipped
sidecar tests do the same by hand (``dir="/tmp"`` in
``tests/test_storage_permissions.py``).

The base is kept to a few characters rather than a descriptive name: rich
wraps a reported path at the terminal width, and a deep enough ``tmp_path``
splits a file name across the wrap, which the status tests assert on as a
contiguous substring. Short paths keep both the socket under the kernel cap
and the asserted names on one line.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest


def pytest_configure(config: pytest.Config) -> None:
    """Point pytest's basetemp at a short path when it owns one."""
    if config.option.basetemp is None:
        config.option.basetemp = Path(tempfile.gettempdir()) / "k"
