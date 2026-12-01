"""LangChain no longer exports the dedicated graph integration."""
import pytest


def test_langgraph_import_requires_its_own_package():
    with pytest.raises(ImportError):
        from kyvvu_langchain import KyvvuLangGraphHandler  # noqa: F401 - verify removed public import
