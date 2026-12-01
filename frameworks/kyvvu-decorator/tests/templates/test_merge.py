"""Tests for the deep_merge utility."""
from __future__ import annotations

from kyvvu_templates import deep_merge


def test_simple_flat_merge():
    """Overlay wins on conflicts."""
    base = {"a": 1, "b": 2}
    overlay = {"b": 99, "c": 3}
    result = deep_merge(base, overlay)
    assert result == {"a": 1, "b": 99, "c": 3}


def test_nested_dict_merge():
    """Nested dicts merge recursively."""
    base = {"a": {"x": 1, "y": 2}}
    overlay = {"a": {"y": 99, "z": 3}}
    result = deep_merge(base, overlay)
    assert result == {"a": {"x": 1, "y": 99, "z": 3}}


def test_list_in_overlay_replaces_base():
    """Lists are replaced, not extended."""
    base = {"items": [1, 2, 3]}
    overlay = {"items": [4, 5]}
    result = deep_merge(base, overlay)
    assert result == {"items": [4, 5]}


def test_missing_keys_in_overlay_filled_from_base():
    base = {"a": 1, "b": 2}
    overlay = {"c": 3}
    result = deep_merge(base, overlay)
    assert result == {"a": 1, "b": 2, "c": 3}


def test_missing_keys_in_base_filled_from_overlay():
    base = {"a": 1}
    overlay = {"b": 2, "c": 3}
    result = deep_merge(base, overlay)
    assert result == {"a": 1, "b": 2, "c": 3}


def test_explicit_none_in_overlay_overrides():
    """An explicit None in overlay overrides a base value."""
    base = {"a": 1, "b": "hello"}
    overlay = {"b": None}
    result = deep_merge(base, overlay)
    assert result == {"a": 1, "b": None}


def test_inputs_not_mutated():
    """Neither base nor overlay is mutated."""
    base = {"a": {"x": 1}}
    overlay = {"a": {"y": 2}}
    base_copy = {"a": {"x": 1}}
    overlay_copy = {"a": {"y": 2}}
    deep_merge(base, overlay)
    assert base == base_copy
    assert overlay == overlay_copy


def test_empty_base():
    result = deep_merge({}, {"a": 1, "b": 2})
    assert result == {"a": 1, "b": 2}


def test_empty_overlay():
    result = deep_merge({"a": 1, "b": 2}, {})
    assert result == {"a": 1, "b": 2}


def test_both_empty():
    result = deep_merge({}, {})
    assert result == {}


def test_same_structure_different_values():
    """Overlay values win at leaves."""
    base = {"a": 1, "b": {"x": 10, "y": 20}}
    overlay = {"a": 2, "b": {"x": 11, "y": 21}}
    result = deep_merge(base, overlay)
    assert result == {"a": 2, "b": {"x": 11, "y": 21}}


def test_deeply_nested():
    base = {"a": {"b": {"c": {"d": 1}}}}
    overlay = {"a": {"b": {"c": {"e": 2}}}}
    result = deep_merge(base, overlay)
    assert result == {"a": {"b": {"c": {"d": 1, "e": 2}}}}


def test_non_trivial_list_replacement():
    """Non-trivial lists in overlay replace base."""
    base = {"tags": ["alpha", "beta", "gamma"], "count": 3}
    overlay = {"tags": ["delta"]}
    result = deep_merge(base, overlay)
    assert result == {"tags": ["delta"], "count": 3}
