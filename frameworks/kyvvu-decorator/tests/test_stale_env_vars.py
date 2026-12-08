"""Tests that stale env var references are removed from the codebase."""
from __future__ import annotations

import pathlib

SDK_ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_no_kv_block_on_violation():
    """KV_BLOCK_ON_VIOLATION must not appear anywhere in the decorator integration."""
    this_file = pathlib.Path(__file__).resolve()
    violations = []
    for pattern in ("kyvvu/**/*.py", "tests/**/*.py", ".env.example"):
        for path in SDK_ROOT.glob(pattern):
            if path.resolve() == this_file:
                continue
            content = path.read_text()
            for lineno, line in enumerate(content.splitlines(), 1):
                if "KV_BLOCK_ON_VIOLATION" in line:
                    violations.append(f"{path.relative_to(SDK_ROOT)}:{lineno}: {line.strip()}")

    assert violations == [], (
        "Found KV_BLOCK_ON_VIOLATION references (stale):\n"
        + "\n".join(violations)
    )
