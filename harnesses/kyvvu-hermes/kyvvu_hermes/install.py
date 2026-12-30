"""Install the Kyvvu plugin into a Hermes home, and take it out again.

Setup copies the plugin to ``<hermes home>/plugins/kyvvu`` and adds ``kyvvu``
to ``plugins.enabled`` in ``<hermes home>/config.yaml``. What was there before
is kept in ``install.json`` so uninstall can put it back.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import yaml

from kyvvu_hermes import plugin_source_path
from kyvvu_hermes.config import read_json, secure_write

PLUGIN_NAME = "kyvvu"
PLUGIN_FILES = ("__init__.py", "plugin.yaml")


class InstallError(Exception):
    """The Hermes home cannot be changed as asked."""


def hermes_home(explicit: str = "") -> Path:
    """The Hermes home: the given path, ``HERMES_HOME`` or ``~/.hermes``."""
    return Path(explicit or os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def owner_warning(home: Path) -> str:
    """Why Hermes would block every call when it runs as another user than this command, or ``""``."""
    if not home.is_dir() or home.stat().st_uid == os.getuid():
        return ""
    return (f"{home} belongs to another user than the one running kyvvu-hermes. The settings of Kyvvu are saved "
            "for the user who runs setup, so a Hermes that runs as another user cannot read them and blocks every "
            "tool call. Run setup as the user that runs Hermes (Hermes Docker image: `docker exec -u hermes`).")


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _enabled(document: Any) -> list[Any]:
    plugins = document.get("plugins") if isinstance(document, dict) else None
    enabled = plugins.get("enabled") if isinstance(plugins, dict) else None
    return enabled if isinstance(enabled, list) else []


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise InstallError(f"cannot read {path}: {exc}") from exc
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise InstallError(f"{path} does not hold a YAML mapping")
    return document


def plugin_installed(home: Path) -> bool:
    """Whether the installed plugin files equal the packaged ones."""
    source = plugin_source_path()
    target = home / "plugins" / PLUGIN_NAME
    return all(
        (target / name).is_file() and (target / name).read_bytes() == (source / name).read_bytes()
        for name in PLUGIN_FILES
    )


def plugin_enabled(home: Path) -> bool:
    try:
        return PLUGIN_NAME in _enabled(_load_yaml(home / "config.yaml"))
    except InstallError:
        return False


def install(home: Path, record_path: Path) -> list[str]:
    """Copy and enable the plugin. Returns what changed; empty on a repeat."""
    if not home.is_dir():
        raise InstallError(
            f"no Hermes home at {home}. Install Hermes Agent first, or pass --hermes-home."
        )
    changes: list[str] = []
    record = read_json(record_path)
    target = home / "plugins" / PLUGIN_NAME
    if target.exists() and not record.get("plugin_dir") and not (target / "plugin.yaml").is_file():
        raise InstallError(f"{target} exists and is not a Hermes plugin; move it away first")
    if not plugin_installed(home):
        target.mkdir(parents=True, exist_ok=True)
        for name in PLUGIN_FILES:
            shutil.copyfile(plugin_source_path() / name, target / name)
        changes.append(f"installed the plugin in {target}")
    config_path = home / "config.yaml"
    document = _load_yaml(config_path)
    if PLUGIN_NAME not in _enabled(document):
        previous = config_path.read_text(encoding="utf-8") if config_path.exists() else None
        plugins = document.setdefault("plugins", {})
        if not isinstance(plugins, dict):
            raise InstallError(f"'plugins' in {config_path} is not a mapping")
        enabled = plugins.get("enabled")
        plugins["enabled"] = [*(enabled if isinstance(enabled, list) else []), PLUGIN_NAME]
        disabled = plugins.get("disabled")
        if isinstance(disabled, list) and PLUGIN_NAME in disabled:
            plugins["disabled"] = [name for name in disabled if name != PLUGIN_NAME]
        written = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
        config_path.write_text(written, encoding="utf-8")
        record.update(config_previous=previous, config_written=_digest(written))
        changes.append(f"enabled the plugin in {config_path}")
    if changes or not record:
        record.update(hermes_home=str(home), plugin_dir=str(target))
        secure_write(record_path, json.dumps(record, indent=2, sort_keys=True) + "\n")
    return changes


def uninstall(record_path: Path) -> list[str]:
    """Remove the plugin and restore ``config.yaml``. Returns what changed."""
    record = read_json(record_path)
    if not record.get("hermes_home"):
        return []
    home = Path(record["hermes_home"])
    changes: list[str] = []
    target = home / "plugins" / PLUGIN_NAME
    if target.is_dir():
        shutil.rmtree(target)
        changes.append(f"removed {target}")
    config_path = home / "config.yaml"
    if config_path.exists():
        current = config_path.read_text(encoding="utf-8")
        if "config_written" in record and _digest(current) == record["config_written"]:
            # Untouched since setup: put the previous file back byte for byte.
            if record.get("config_previous") is None:
                config_path.unlink()
            else:
                config_path.write_text(record["config_previous"], encoding="utf-8")
            changes.append(f"restored {config_path}")
        else:
            document = _load_yaml(config_path)
            if PLUGIN_NAME in _enabled(document):
                document["plugins"]["enabled"] = [name for name in _enabled(document) if name != PLUGIN_NAME]
                config_path.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")
                changes.append(f"removed the plugin from plugins.enabled in {config_path}")
    record_path.unlink(missing_ok=True)
    return changes
