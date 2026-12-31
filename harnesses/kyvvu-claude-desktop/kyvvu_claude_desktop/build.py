"""Build ``kyvvu.zip``, the plugin that a user uploads to Claude.

The plugin holds the API key of that user. Claude copies it to every machine it
starts for the account.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from kyvvu_claude_desktop import plugin_source_path
from kyvvu_claude_desktop.config import Config, secure_dir

KEY_FIELDS = ("api_key", "api_url", "agent_key", "environment", "fail_mode")


def build_plugin(output: Path, wheels: list[Path], config: Config) -> Path:
    """Write the plugin, readable by its owner only. Without a key it logs to a file."""
    source = plugin_source_path()
    if not output.parent.exists():
        secure_dir(output.parent)
    output.unlink(missing_ok=True)
    output.touch(mode=0o600)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                archive.write(path, f"kyvvu/{path.relative_to(source)}")
        for wheel in wheels:
            archive.write(wheel, f"kyvvu/wheels/{wheel.name}")
        if not config.local:
            key = {name: getattr(config, name) for name in KEY_FIELDS}
            archive.writestr("kyvvu/kyvvu-key.json", json.dumps(key, indent=2) + "\n")
    return output
