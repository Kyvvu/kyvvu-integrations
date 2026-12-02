"""Bound capture traversal and give each retained child its own allowance.

Every child receives its own allowance, so a large payload cannot consume a
sibling's allowance. Sizes of omitted values use len(), never serialization.
"""
from __future__ import annotations

from itertools import islice
from typing import Any

from kyvvu_templates import limits

MAX_STRING = 16_384
MAX_ENTRIES = 1000
MAX_VIEW = 65_536
MAX_VIEW_DEPTH = 16


def bounded(value: Any) -> tuple[Any, list[dict[str, Any]]]:
    """Return a bounded data view and source paths omitted from that view."""
    try:
        limits.data_size(value, MAX_VIEW)
        return value, []
    except limits.BudgetError:
        pass
    truncated: list[dict[str, Any]] = []
    active: set[int] = set()

    def mark(item: Any, path: list[str | int]) -> None:
        truncated.append({'path': path, 'original_size': len(item),
                          'unit': 'characters' if isinstance(item, str) else 'entries'})

    def visit(item: Any, path: list[str | int], allowance: int) -> Any:
        if isinstance(item, str):
            end = min(MAX_STRING, max(0, allowance))
            if len(item) > end:
                mark(item, path)
                suffix = f'... [truncated, {len(item)} chars total]'
                return item[:max(0, end - len(suffix))] + suffix[:end]
            return item
        if not isinstance(item, (dict, list, tuple, set)):
            return item
        if id(item) in active or len(path) >= MAX_VIEW_DEPTH:
            mark(item, path)
            return {} if isinstance(item, dict) else type(item)()
        count = min(len(item), MAX_ENTRIES, max(0, (allowance - 1) // 64))
        if count < len(item):
            mark(item, path)
        active.add(id(item))
        share = max(0, (allowance - 1) // max(1, count))
        if isinstance(item, dict):
            result: Any = {}
            for key, child in islice(item.items(), count):
                # Keys are routing paths: never silently rename them.
                if not isinstance(key, str) or len(key) > share // 2:
                    raise limits.BudgetError('Template context key budget exceeded')
                result[key] = visit(child, [*path, key], share - len(key) - 1)
        else:
            children = [visit(child, [*path, i], share - 1) for i, child in enumerate(islice(item, count))]
            result = tuple(children) if isinstance(item, tuple) else set(children) if isinstance(item, set) else children
        active.remove(id(item))
        return result

    return visit(value, [], MAX_VIEW), truncated
