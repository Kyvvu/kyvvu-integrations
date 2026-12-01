"""Tests for template loader — pyyaml missing scenario."""
from __future__ import annotations

from unittest.mock import patch

import pytest


def test_pyyaml_missing_raises_import_error():
    """load() raises ImportError with install hint when pyyaml is absent."""
    with patch.dict("sys.modules", {"yaml": None}):
        import kyvvu_templates.loader as loader_mod
        original_available = loader_mod._YAML_AVAILABLE
        loader_mod._YAML_AVAILABLE = False
        try:
            from kyvvu.templates import load
            with pytest.raises(ImportError, match="pyyaml"):
                load("decorator")
        finally:
            loader_mod._YAML_AVAILABLE = original_available
