"""Kyvvu callback handlers for LangChain."""

from .langchain import KyvvuLangChainHandler
from kyvvu_langchain.__version__ import __version__
from ._approval import approval_answer
from kyvvu_langchain._registration import register_client

# Names this package on every request to the platform, after the decorator integration
# (when there is one) has registered itself, so the integration wins.
register_client()

__all__ = ["KyvvuLangChainHandler", "approval_answer", "__version__"]
