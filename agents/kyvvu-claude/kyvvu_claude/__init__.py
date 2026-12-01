"""Kyvvu compliance integration for Claude Code."""

from importlib import resources
from pathlib import Path

from kyvvu_claude.__version__ import __version__
from kyvvu_engine import register_client

_claude_code_template = resources.files(__package__) / "templates" / "claude-code.template.yaml"


def bundled_manifest_path() -> Path:
    """Return this integration's packaged Claude Code Safety example."""
    return Path(str(resources.files("kyvvu_claude") / "manifests" / "claude-code-safety.yaml"))


# Names this package on every request to the platform, after the SDK (when
# there is one) has registered itself, so the integration wins.
register_client("kyvvu-claude", __version__)

__all__ = ["__version__", "bundled_manifest_path"]
