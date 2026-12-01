# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Deep-merge utility for template behavior dicts.

Used to overlay caller-provided overrides on top of template-matched
defaults. Neither input dict is mutated.
"""
from __future__ import annotations

from typing import Any


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict merging *overlay* on top of *base*.

    Merge semantics:
    - Nested dicts merge recursively.
    - Leaf values: overlay wins.
    - Lists: overlay replaces base (no extension).
    - Missing keys on either side fill from the other.
    - An explicit ``None`` in overlay overrides a base value.
    - A missing key in overlay does not override.

    Neither *base* nor *overlay* is mutated.

    Args:
        base: The base dict (e.g. from template match).
        overlay: The overlay dict (e.g. caller-provided overrides).

    Returns:
        A new merged dict.

    Example::

        >>> deep_merge({"a": 1, "b": {"x": 10}}, {"b": {"y": 20}, "c": 3})
        {'a': 1, 'b': {'x': 10, 'y': 20}, 'c': 3}
    """
    result: dict[str, Any] = {}

    all_keys = dict.fromkeys((*base, *overlay))
    for key in all_keys:
        if key in overlay and key in base:
            base_val = base[key]
            over_val = overlay[key]
            if isinstance(base_val, dict) and isinstance(over_val, dict):
                result[key] = deep_merge(base_val, over_val)
            else:
                # Leaf: overlay wins (including explicit None)
                result[key] = over_val
        elif key in overlay:
            result[key] = overlay[key]
        else:
            result[key] = base[key]

    return result
