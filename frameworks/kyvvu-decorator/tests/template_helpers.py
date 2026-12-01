"""Shared helper: a minimal template that covers every task boundary."""
from __future__ import annotations

_BOUNDARIES = ("task.start", "task.end", "task.error", "task.idle")


def covering_yaml(name: str) -> str:
    """YAML for a template named *name* with one rule per ``task.*`` type."""
    rules = "\n".join(
        f"  - id: r{i}\n    match: {{kind: {t}}}\n    behavior: {{kind: {t}}}"
        for i, t in enumerate(_BOUNDARIES)
    )
    return f"name: {name}\nversion: '1.0'\nrules:\n{rules}\n"
