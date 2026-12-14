"""Kyvvu policy enforcement for Hermes Agent."""

from importlib import resources
from pathlib import Path

from kyvvu_hermes.__version__ import __version__


def bundled_manifest_path() -> Path:
    """Return the packaged Hermes Safety example manifest."""
    return Path(str(resources.files("kyvvu_hermes") / "manifests" / "hermes-safety.yaml"))


def plugin_source_path() -> Path:
    """Return the directory of the Hermes plugin that setup copies into Hermes."""
    return Path(str(resources.files("kyvvu_hermes") / "hermes_plugin"))


__all__ = ["__version__", "bundled_manifest_path", "plugin_source_path"]
