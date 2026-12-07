"""Policy enforcement for Pydantic AI's native capability lifecycle."""
from .capability import KyvvuCapability
from .config import Config, register

from ._registration import register_client as _register_client

_register_client()

__all__ = ['KyvvuCapability', 'Config', 'register']
