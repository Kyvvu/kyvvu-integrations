"""Direct console entry point for Claude Code hook invocations."""

from __future__ import annotations

import json
import sys

from kyvvu_claude.hooks import handle_hook


def main() -> None:
    """Read a hook event from stdin and write its decision to stdout."""
    json.dump(handle_hook(), sys.stdout)
