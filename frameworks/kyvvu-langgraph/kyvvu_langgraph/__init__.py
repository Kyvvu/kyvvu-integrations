"""Kyvvu callback handler for LangGraph."""

from .langgraph import KyvvuLangGraphHandler
from .__version__ import __version__
from kyvvu import register_client

register_client("kyvvu-langgraph", __version__)

__all__ = ["KyvvuLangGraphHandler", "__version__"]
