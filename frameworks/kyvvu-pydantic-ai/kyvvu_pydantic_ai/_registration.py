"""Register this integration on old and new engine releases."""
from inspect import signature
from typing import Any

from importlib.metadata import version

__version__ = version("kyvvu-pydantic-ai")


def register_client() -> None:
    """Use optional engine metadata only when the installed engine supports it."""
    from kyvvu_engine import register_client as register

    options: dict[str, Any] = {
        "upgrade_command": 'pip install -U kyvvu-pydantic-ai',
        "warning_modules": ('kyvvu_pydantic_ai', 'pydantic_ai'),
    }
    supported = signature(register).parameters
    options = {key: value for key, value in options.items() if key in supported}
    register('kyvvu-pydantic-ai', __version__, **options)
