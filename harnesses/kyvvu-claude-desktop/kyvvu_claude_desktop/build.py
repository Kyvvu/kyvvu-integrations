"""Build the two files that a user uploads to Claude.

``kyvvu.zip`` is the plugin. It is the same for everybody and holds no key.
``kyvvu-key.zip`` is a plugin of one user that holds nothing but the API key.
Claude copies both to every machine it starts for the account. An update of the
first does not touch the second.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from kyvvu_claude_desktop import plugin_source_path
from kyvvu_claude_desktop.__version__ import __version__
from kyvvu_claude_desktop.config import Config, secure_dir

KEY_FIELDS = ("api_key", "api_url", "agent_key", "environment")


def _json(value: object) -> str:
    return json.dumps(value, indent=2) + "\n"


def build_plugin(output: Path, wheels: list[Path]) -> Path:
    """Write the plugin with the given wheels."""
    source = plugin_source_path()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, f"kyvvu/{path.relative_to(source)}")
        for wheel in wheels:
            archive.write(wheel, f"kyvvu/wheels/{wheel.name}")
    return output


def build_key(output: Path, config: Config) -> Path:
    """Write the key plugin of one user, readable by its owner only."""
    if not output.parent.exists():
        secure_dir(output.parent)
    output.unlink(missing_ok=True)
    output.touch(mode=0o600)
    manifest = {
        "name": "kyvvu-key", "displayName": "Kyvvu key", "version": __version__,
        "description": f"API key of the agent {config.agent_key}, for the plugin Kyvvu. Do not share this plugin.",
        "author": {"name": "Kyvvu B.V."},
    }
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("kyvvu-key/.claude-plugin/plugin.json", _json(manifest))
        archive.writestr("kyvvu-key/kyvvu-key.json", _json({name: getattr(config, name) for name in KEY_FIELDS}))
    return output
