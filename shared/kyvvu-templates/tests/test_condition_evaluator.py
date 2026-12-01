"""name_pattern searches the name, case-insensitively (#576)."""

from __future__ import annotations

from kyvvu_templates.condition_evaluator import evaluate


def test_name_pattern_matches_anywhere_in_name() -> None:
    assert evaluate({"name": "do_search_web"}, {"name_pattern": "search"})


def test_name_pattern_is_case_insensitive() -> None:
    assert evaluate({"name": "SearchWeb"}, {"name_pattern": "searchweb"})


def test_caret_and_dollar_anchor() -> None:
    assert evaluate({"name": "search_web"}, {"name_pattern": "^search"})
    assert not evaluate({"name": "do_search_web"}, {"name_pattern": "^search"})
    assert not evaluate({"name": "search_web_v2"}, {"name_pattern": "web$"})
    assert evaluate({"name": "search_web"}, {"name_pattern": "web$"})


def test_missing_name_never_matches() -> None:
    assert not evaluate({}, {"name_pattern": ".*"})
