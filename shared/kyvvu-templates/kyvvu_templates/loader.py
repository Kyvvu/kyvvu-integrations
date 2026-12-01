# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""YAML template file loading.

Loads a template YAML file from the filesystem. Requires ``pyyaml>=6.0``;
raises :class:`ImportError` with an install hint when ``yaml`` is missing.

This is the integration-agnostic loader: callers pass the path to their own
template file. The templates themselves live with their integration (e.g. the
SDK's ``kyvvu/templates/*.template.yaml`` or kyvvu-claude's template).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.schema import TemplateError

try:
    import yaml as _yaml
    _YAML_AVAILABLE = True
except ImportError:
    _yaml = None  # type: ignore[assignment]
    _YAML_AVAILABLE = False


def load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML template file from *path*.

    Args:
        path: Filesystem path to a ``.yaml`` template file.

    Returns:
        Parsed template dict.

    Raises:
        ImportError: When ``pyyaml`` is not installed.
        FileNotFoundError: When *path* does not exist.
        ValueError: When the YAML root is not a mapping.
    """
    _require_yaml()
    if not path.exists():
        raise FileNotFoundError(f"Template file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        text = fh.read(limits.MAX_TEMPLATE + 1)
    try:
        limits.check_size(len(text), limits.MAX_TEMPLATE)
        data = _yaml.safe_load(text)
        limits.data_size(data, limits.MAX_TEMPLATE)
    except (limits.BudgetError, RecursionError) as exc:
        raise TemplateError(f"Template load budget exceeded: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Template file must be a YAML mapping: {path}")
    return data


def _require_yaml() -> None:
    if not _YAML_AVAILABLE:
        raise ImportError(
            "pyyaml is required for kyvvu template support. "
            "Install it with: pip install pyyaml"
        )
