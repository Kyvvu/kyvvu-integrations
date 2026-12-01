"""Kyvvu Guardian for the OWASP Agent Control Standard (ACS)."""

from importlib import resources
from typing import Any

from kyvvu_acs.__version__ import __version__

# The ``acs`` entry in the ``kyvvu.templates`` group — a traversable path the
# template loader reads lazily, so importing this package does not read the YAML.
_acs_template = resources.files(__package__) / "templates" / "acs.template.yaml"

_client_registered = False


def register_client_once() -> None:
    """Name this package on every platform request (#791), importing the engine lazily.

    Deferred out of module import on purpose: importing ``kyvvu_acs`` — and in
    particular the engine-free wire layer ``kyvvu_acs.acs`` — must not drag in
    ``kyvvu_engine``. The Guardian half (``create_app``, the Kyvvu decider)
    calls this when it is actually constructed, which is the only time the
    client name matters.
    """
    global _client_registered
    if _client_registered:
        return
    from kyvvu_engine import register_client

    register_client("kyvvu-acs", __version__)
    _client_registered = True

# Every public name is resolved lazily, so importing the package (and firing the
# template/CLI entry points) pulls in neither FastAPI, the engine, nor even
# ``Settings`` until something actually asks for it — which is what lets the
# engine-free wire layer ``kyvvu_acs.acs`` import the parent package without
# dragging ``kyvvu_acs.settings`` (and the engine behind it) in.


def __getattr__(name: str) -> Any:
    """Resolve the public names lazily on first access."""
    if name == "create_app":
        from kyvvu_acs.acs.server import create_app

        return create_app
    if name == "KyvvuGuardian":
        from kyvvu_acs.guardian import KyvvuGuardian

        return KyvvuGuardian
    if name == "Settings":
        from kyvvu_acs.settings import Settings

        return Settings
    if name in ("Decider", "Hook", "AcsDecision"):
        from kyvvu_acs.acs import decider

        return getattr(decider, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["AcsDecision", "Decider", "Hook", "KyvvuGuardian", "Settings", "create_app", "__version__"]
