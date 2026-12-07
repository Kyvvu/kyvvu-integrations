"""Register this integration on old and new engine releases."""
from inspect import signature
from typing import Any

from kyvvu_crewai.__version__ import __version__


def register_client() -> None:
    """Use optional engine metadata only when the installed engine supports it."""
    from kyvvu_engine import register_client as register

    options: dict[str, Any] = {
        "upgrade_command": 'pip install -U kyvvu-crewai',
        "warning_modules": ('kyvvu_crewai', 'crewai'),
    }
    supported = signature(register).parameters
    options = {key: value for key, value in options.items() if key in supported}
    register('kyvvu-crewai', __version__, **options)
