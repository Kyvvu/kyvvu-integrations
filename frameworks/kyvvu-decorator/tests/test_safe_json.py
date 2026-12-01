"""Tests for _safe_json serialisation helper.

Covers the engine's capture limits, cyclic references,
bytes, and pydantic models.
"""
from __future__ import annotations

from kyvvu_engine import MAX_COLLECTION_ITEMS, MAX_STRING_LENGTH
from kyvvu._decorator import _safe_json


def test_string_truncation():
    long = "x" * (MAX_STRING_LENGTH + 100)
    result = _safe_json(long)
    assert len(result) == MAX_STRING_LENGTH + 1  # +1 for ellipsis char
    assert result.endswith("\u2026")


def test_list_truncation():
    big_list = list(range(MAX_COLLECTION_ITEMS + 20))
    result = _safe_json(big_list)
    assert len(result) == MAX_COLLECTION_ITEMS + 1  # +1 for count marker
    assert "total" in result[-1]


def test_dict_truncation():
    big_dict = {f"k{i}": i for i in range(100)}
    result = _safe_json(big_dict)
    assert "__truncated__" in result


def test_cyclic_reference_no_infinite_loop():
    """Cyclic references terminate via depth limit."""
    d: dict = {}  # type: ignore[type-arg]
    d["self"] = d
    result = _safe_json(d)
    assert isinstance(result, dict)
    # After MAX_RECURSION_DEPTH, returns type name
    assert "dict" in str(result)


def test_bytes_rendered_safely():
    result = _safe_json(b"binary data")
    assert "bytes" in result.lower()


def test_none_and_primitives_passthrough():
    assert _safe_json(None) is None
    assert _safe_json(True) is True
    assert _safe_json(42) == 42
    assert _safe_json(3.14) == 3.14


def test_pydantic_model_rendered():
    """Pydantic models with model_dump() are serialised."""
    try:
        from pydantic import BaseModel

        class MyModel(BaseModel):
            name: str = "test"
            value: int = 42

        result = _safe_json(MyModel())
        assert isinstance(result, dict)
        assert result["name"] == "test"
    except ImportError:
        pytest.skip("pydantic not installed")


def test_unknown_type_uses_repr():
    class Custom:
        def __repr__(self) -> str:
            return "Custom()"

    result = _safe_json(Custom())
    assert "Custom()" in result


# Need pytest for the skip
import pytest  # noqa: E402
