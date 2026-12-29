"""Pytest configuration for the kyvvu-claude suite.

``tmp_path`` lives under a per-run root named for the full test id. The base is
kept to a few characters rather than a descriptive name: rich wraps a reported
path at the terminal width, and a deep enough ``tmp_path`` splits a file name
across the wrap, which the status tests assert on as a contiguous substring.
Per-test directories and numbering stay pytest's own.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest


def pytest_configure(config: pytest.Config) -> None:
    """Point pytest's basetemp at a short path when it owns one."""
    if config.option.basetemp is None:
        config.option.basetemp = Path(tempfile.gettempdir()) / "k"
