"""Register this integration on old and new engine releases."""
from inspect import signature
from typing import Any

from kyvvu_langchain.__version__ import __version__


def register_client() -> None:
    """Use optional engine metadata only when the installed engine supports it."""
    from kyvvu_engine import register_client as register

    options: dict[str, Any] = {
        "upgrade_command": 'pip install -U kyvvu-langchain',
        "warning_modules": ('kyvvu_langchain', 'langchain', 'langchain_core'),
    }
    supported = signature(register).parameters
    options = {key: value for key, value in options.items() if key in supported}
    register('kyvvu-langchain', __version__, **options)
