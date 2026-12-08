"""Agent pattern YAML is documentation and remains a valid template example."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from kyvvu_templates import BehaviorTemplate


_ROOT = Path(__file__).resolve().parents[4]
_DOCS = _ROOT / "frameworks/kyvvu-decorator/docs/templates"
_SDK_PATTERNS = _ROOT / "frameworks/kyvvu-decorator/kyvvu/templates/patterns"
_PATTERNS = (
    "human-in-the-loop.pattern.yaml",
    "multi-agent.pattern.yaml",
    "rag.pattern.yaml",
    "react.pattern.yaml",
)


def test_reference_patterns_are_kept_in_docs_outside_the_sdk_package() -> None:
    """All four reference patterns move together and leave no decorator integration copies."""
    assert {path.name for path in _DOCS.glob("*.pattern.yaml")} == set(_PATTERNS)
    assert (_DOCS / "README.md").is_file()
    assert list(_SDK_PATTERNS.glob("*.pattern.yaml")) == []


@pytest.mark.parametrize("name", _PATTERNS)
def test_documented_pattern_still_loads_as_a_behavior_template(name: str) -> None:
    """Moving a reference YAML file must preserve its usable rules."""
    template = BehaviorTemplate.from_path(_DOCS / name)
    assert template.rules


def test_reference_patterns_do_not_need_an_sdk_package_data_glob() -> None:
    """Reference snippets are no longer shipped in the kyvvu wheel."""
    pyproject = tomllib.loads((_ROOT / "frameworks/kyvvu-decorator/pyproject.toml").read_text(encoding="utf-8"))
    globs = pyproject["tool"]["setuptools"]["package-data"]["kyvvu"]
    assert not any("patterns/" in pattern for pattern in globs)


def test_template_guide_links_to_the_documented_reference_patterns() -> None:
    """The template guide points at the files after their move."""
    page = _ROOT / "frameworks/kyvvu-decorator/docs/templates.md"
    match = re.search(r"\[Agent Pattern Templates\]\(([^)]+)\)", page.read_text(encoding="utf-8"))
    assert match is not None
    assert (page.parent / match.group(1)).resolve() == _DOCS
