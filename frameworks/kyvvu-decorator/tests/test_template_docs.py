"""The template YAML shown in the docs loads through the validator (#572).

``docs/concepts/templates.md`` once documented ``conditions:`` / ``output:``
keys the loader never read. The example loaded without error and matched every
event to ``{}``. These tests load what the page shows, and every template the
package ships, through the same strict validator a user's file meets.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest

from kyvvu_templates import BehaviorTemplate

_ROOT = Path(__file__).resolve().parents[3]
_PAGE = _ROOT / "frameworks/kyvvu-decorator/docs/templates.md"
_FENCE = re.compile(r"```yaml\n(.*?)```", re.S)


def _template_blocks() -> List[str]:
    """YAML fences on the page that are whole templates (have a ``rules:`` key)."""
    blocks = _FENCE.findall(_PAGE.read_text(encoding="utf-8"))
    return [b for b in blocks if re.search(r"^rules:", b, re.M)]


def _load(text: str, tmp_path: Path) -> BehaviorTemplate:
    path = tmp_path / "t.yaml"
    path.write_text(text, encoding="utf-8")
    return BehaviorTemplate.from_path(path)


def test_the_page_has_a_template_example() -> None:
    assert _template_blocks(), "no whole-template YAML block found on the page"


def test_every_template_on_the_page_loads(tmp_path: Path) -> None:
    for block in _template_blocks():
        assert _load(block, tmp_path).rules


def test_the_read_customer_context_yields_the_documented_properties(tmp_path: Path) -> None:
    tpl = _load(_template_blocks()[0], tmp_path)
    matched = tpl.match({"kind": "step.resource", "name": "read_customer"})
    assert matched
    assert matched["kind"] == "step.resource"
    assert matched["verb"] == "GET"
    assert matched["step_name"] == "read_customer"
    assert matched["properties"]["target"]["table"] == "customer-data"


def test_the_fallback_rule_catches_everything_else(tmp_path: Path) -> None:
    tpl = _load(_template_blocks()[0], tmp_path)
    assert tpl.match({"kind": "step.exec", "name": "other"}) == {
        "kind": "step.unknown",
        "step_name": "other",
    }


_TEMPLATES = sorted(
    [*(_ROOT / "frameworks/kyvvu-decorator/kyvvu/templates").glob("*.template.yaml"),
     *(_ROOT / "frameworks/kyvvu-decorator/docs/templates").glob("*.pattern.yaml"),
     _ROOT / "agents/kyvvu-claude/kyvvu_claude/templates/claude-code.template.yaml"]
)


def test_documented_reference_patterns_are_included_in_template_validation() -> None:
    pattern_names = {path.name for path in _TEMPLATES if path.suffixes[-2:] == [".pattern", ".yaml"]}
    assert pattern_names == {
        "human-in-the-loop.pattern.yaml",
        "multi-agent.pattern.yaml",
        "rag.pattern.yaml",
        "react.pattern.yaml",
    }


@pytest.mark.parametrize("path", _TEMPLATES, ids=lambda p: p.name)
def test_every_bundled_or_documented_template_passes_the_validator(path: Path) -> None:
    assert BehaviorTemplate.from_path(path).rules
