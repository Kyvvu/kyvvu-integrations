"""Kyvvu compliance integration for Claude Code."""

import os
from importlib import resources
from pathlib import Path

from kyvvu_claude.__version__ import __version__
from kyvvu_claude._registration import register_client

# Set before the engine is imported, so a project's .env cannot configure the hook or kyvvu-serve.
os.environ.setdefault("KYVVU_ENGINE_SKIP_DOTENV", "1")

_claude_code_template = resources.files(__package__) / "templates" / "claude-code.template.yaml"


def bundled_manifest_path() -> Path:
    """Return this integration's packaged Claude Code Safety example."""
    return Path(str(resources.files("kyvvu_claude") / "manifests" / "claude-code-safety.yaml"))


# Names this package on every request to the platform, after the decorator integration (when
# there is one) has registered itself, so the integration wins.
register_client()

__all__ = ["__version__", "bundled_manifest_path"]
