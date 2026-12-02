"""Truncate copied payloads only, after full-value classification."""
from __future__ import annotations

from itertools import islice
from typing import Any

from kyvvu_templates import limits

MAX_STRING = 16_384
MAX_ENTRIES = 1000
MAX_VIEW = 65_536
MAX_VIEW_DEPTH = 16
MAX_MARKERS = 32
MAX_PATH = 256


def bounded(value: Any) -> tuple[Any, list[dict[str, Any]]]:
    """Copy a bounded payload with bounded, counted truncation provenance."""
    try:
        limits.data_size(value, MAX_VIEW)
        return value, []
    except limits.BudgetError:
        pass
    truncated: list[dict[str, Any]] = []

    def mark(item: Any, path: list[str | int], depth: int) -> None:
        limits.current().tick()
        if len(truncated) < MAX_MARKERS:
            marker = {'path': path, 'original_size': len(item),
                      'unit': 'characters' if isinstance(item, str) else 'entries'}
            if len(path) < depth or sum(len(str(part)) for part in path) >= MAX_PATH:
                marker['path_clipped'] = True
            truncated.append(limits.current().result(marker))

    def child_path(path: list[str | int], key: str | int) -> list[str | int]:
        remaining = max(0, MAX_PATH - sum(len(str(part)) for part in path))
        if not remaining or isinstance(key, int) and len(str(key)) > remaining:
            return path
        part = key[:remaining] if isinstance(key, str) else key
        limits.current().allocate(1 + sum(len(str(item)) for item in path) + len(str(part)))
        return [*path, part]

    def visit(item: Any, path: list[str | int], allowance: int, depth: int = 0) -> Any:
        limits.current().tick()
        if isinstance(item, str):
            end = min(MAX_STRING, max(0, allowance // 4))
            if len(item.encode('utf-8', errors='surrogatepass')) > allowance or len(item) > MAX_STRING:
                mark(item, path, depth)
                suffix = f'... [truncated, {len(item)} chars total]'
                return item[:max(0, end - len(suffix))] + suffix[:end]
            return item
        if not isinstance(item, (dict, list, tuple, set)):
            return item
        if depth >= MAX_VIEW_DEPTH:
            mark(item, path, depth)
            return {} if isinstance(item, dict) else []
        count = min(len(item), MAX_ENTRIES, max(0, (allowance - 1) // 64))
        if count < len(item):
            mark(item, path, depth)
        share = max(0, (allowance - 1) // max(1, count))
        if isinstance(item, dict):
            result: Any = {}
            for key, child in islice(item.items(), count):
                if not isinstance(key, str) or len(key.encode('utf-8', errors='surrogatepass')) > share // 2:
                    mark(item, path, depth)
                    continue
                result[key] = visit(child, child_path(path, key), share - len(key.encode('utf-8', errors='surrogatepass')) - 1, depth + 1)
        else:
            children = [visit(child, child_path(path, i), share - 1, depth + 1) for i, child in enumerate(islice(item, count))]
            result = tuple(children) if isinstance(item, tuple) else children
        return result

    result = visit(value, [], MAX_VIEW)
    limits.current().result(result)
    return result, truncated


def payload(fields: dict[str, Any]) -> dict[str, Any]:
    """Keep the chosen identity while bounding copied fields and their markers."""
    try:
        limits.data_size(fields)
        return fields
    except limits.BudgetError:
        pass
    copied = {key: fields[key] for key in ('input', 'output', 'properties', 'meta') if key in fields}
    copied, markers = bounded(copied)
    result = {**fields, **copied}
    if markers:
        result['properties'] = {**(result.get('properties') or {}), 'template_truncation': markers}
    limits.current().result(result)
    limits.data_size(result)
    return result
