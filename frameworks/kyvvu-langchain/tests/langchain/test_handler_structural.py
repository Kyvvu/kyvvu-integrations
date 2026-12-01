"""Structural tests — verify langchain.py delegates to FrameworkAdapter.

No Behavior construction, no direct runner calls, no direct template matching
in the handler body.
"""
from __future__ import annotations

import pathlib


_LANGCHAIN_PY = pathlib.Path(__file__).resolve().parents[2] / "kyvvu_langchain" / "langchain.py"


def _read_method_bodies() -> str:
    """Read langchain.py and extract only method body lines (skip imports/top-level)."""
    lines = _LANGCHAIN_PY.read_text().splitlines()
    body_lines = []
    in_class = False
    for line in lines:
        if line.startswith("class "):
            in_class = True
        if in_class:
            body_lines.append(line)
    return "\n".join(body_lines)


def test_no_behavior_construction():
    """No Behavior(...) or .model_copy( in method bodies."""
    body = _read_method_bodies()
    assert "Behavior(" not in body, "langchain.py must not construct Behavior directly"
    assert ".model_copy(" not in body, "langchain.py must not call .model_copy"


def test_no_direct_runner_evaluate_or_record():
    """No runner.evaluate or runner.record calls in method bodies."""
    body = _read_method_bodies()
    assert "runner.evaluate" not in body, "langchain.py must not call runner.evaluate directly"
    assert "runner.record" not in body, "langchain.py must not call runner.record directly"


def test_no_direct_template_match():
    """No BehaviorTemplate.match() call in method bodies."""
    body = _read_method_bodies()
    assert "BehaviorTemplate.match" not in body
    assert "_TEMPLATE.match" not in body
    assert "self.template.match" not in body, "langchain.py must delegate to self.match()"


def test_no_silent_template_fallback():
    """No _TEMPLATE = None pattern."""
    content = _LANGCHAIN_PY.read_text()
    assert "_TEMPLATE = None" not in content
