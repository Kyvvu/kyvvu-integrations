"""Compatibility access to the template's derived context."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from kyvvu_acs.acs.decider import Hook


def build_context(hook: Hook) -> dict[str, Any]:
    """Return the legacy flat context, computed entirely by the template."""
    from kyvvu_acs.mapping.mapper import _TEMPLATE

    scope = _TEMPLATE.prepare_context(asdict(hook))
    keys = _TEMPLATE._data["legacy_context_keys"]
    return {key: scope[key] for key in keys}
