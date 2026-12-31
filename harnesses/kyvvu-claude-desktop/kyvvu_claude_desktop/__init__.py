"""Kyvvu logging for the Claude app: desktop, web and phone."""

from importlib import resources
from pathlib import Path

from kyvvu_claude_desktop.__version__ import __version__


def bundled_manifest_path() -> Path:
    """Return the manifest that is used without an API key."""
    return Path(str(resources.files("kyvvu_claude_desktop") / "manifests" / "claude-desktop.yaml"))


def plugin_source_path() -> Path:
    """Return the directory of the Claude plugin."""
    return Path(str(resources.files("kyvvu_claude_desktop") / "plugin"))


__all__ = ["__version__", "bundled_manifest_path", "plugin_source_path"]
