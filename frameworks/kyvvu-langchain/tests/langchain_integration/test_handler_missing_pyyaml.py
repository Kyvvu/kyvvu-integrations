"""Test that handler construction raises ImportError when pyyaml is absent."""
from __future__ import annotations

import pytest


def test_missing_pyyaml_raises_import_error():
    """When pyyaml is mocked as absent, handler construction raises ImportError."""
    import kyvvu_templates.loader as loader_mod

    original = loader_mod._YAML_AVAILABLE
    loader_mod._YAML_AVAILABLE = False
    try:
        from kyvvu import Kyvvu
        from kyvvu_langchain import KyvvuLangChainHandler

        # Kyvvu itself needs no template here — template=None bypasses the loader
        kv = Kyvvu(api_key="k", agent_key="bot", agent_id="ag-1", template=None)

        # The LangChain handler should fail because it tries to load "langchain" template
        with pytest.raises(ImportError, match="pyyaml"):
            KyvvuLangChainHandler(kv)
    finally:
        loader_mod._YAML_AVAILABLE = original
