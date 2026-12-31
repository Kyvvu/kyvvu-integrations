"""Kyvvu logging for the Claude app: desktop, web and phone."""

from importlib import resources
from pathlib import Path

from kyvvu_claude_desktop.__version__ import __version__


def log_only_path() -> Path:
    """Return the file without policies that is used without an API key."""
    return Path(str(resources.files("kyvvu_claude_desktop") / "log-only.yaml"))


def plugin_source_path() -> Path:
    """Return the directory of the Claude plugin."""
    return Path(str(resources.files("kyvvu_claude_desktop") / "plugin"))


__all__ = ["__version__", "log_only_path", "plugin_source_path"]
