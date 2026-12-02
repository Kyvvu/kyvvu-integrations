"""Conservatively restrict native prompts; never prove a human answered."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sysconfig
import sys
from pathlib import Path
from typing import Any

from kyvvu_claude import session


def _managed_directory() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if sys.platform == "win32":
        return Path("C:/Program Files/ClaudeCode")
    return Path("/etc/claude-code")


def _children(directory: Path) -> list[Path]:
    try:
        return list(directory.iterdir())
    except FileNotFoundError:
        return []


def _project_roots(cwd: Path) -> set[Path]:
    roots = {cwd}
    for parent in (cwd, *cwd.parents):
        marker = parent / ".git"
        try:
            marker.stat()
        except FileNotFoundError:
            continue
        roots.add(parent)
        if not marker.is_dir():
            value = marker.read_text().strip()
            if not value.startswith("gitdir: "):
                raise ValueError("invalid git directory reference")
            gitdir = (parent / value.removeprefix("gitdir: ")).resolve()
            common = gitdir / "commondir"
            roots.add((gitdir / common.read_text().strip()).resolve().parent)
        break
    return roots


def _plugin_paths(user_dir: Path) -> list[Path]:
    registry = user_dir / "plugins/installed_plugins.json"
    paths = [registry]
    try:
        plugins = json.loads(registry.read_text())["plugins"]
    except FileNotFoundError:
        plugins = {}
    roots = {Path(entry["installPath"]) for entries in plugins.values() for entry in entries}
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        roots.add(Path(os.environ["CLAUDE_PLUGIN_ROOT"]))
    for root in roots:
        paths.append(root / "hooks/hooks.json")
        manifest = root / ".claude-plugin/plugin.json"
        paths.append(manifest)
        try:
            hooks = json.loads(manifest.read_text()).get("hooks", [])
        except FileNotFoundError:
            continue
        for hook in hooks if isinstance(hooks, list) else [hooks]:
            if isinstance(hook, str):
                referenced = root / hook.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                referenced.stat()  # a declared hook source must exist and be readable
                paths.append(referenced)
            elif not isinstance(hook, dict):
                raise ValueError("invalid plugin hooks")
    return paths


def _settings_paths(cwd: Path, user_dir: Path) -> list[Path]:
    managed = _managed_directory()
    return [
        user_dir / "settings.json", managed / "managed-settings.json",
        *(path for path in _children(managed / "managed-settings.d")
          if path.suffix == ".json" and not path.name.startswith(".")),
        *(root / ".claude" / name for root in sorted(_project_roots(cwd))
          for name in ("settings.json", "settings.local.json")),
        *_plugin_paths(user_dir),
    ]


def refresh(event: dict[str, Any], root: Path) -> bool:
    """Cache detected permission hooks, invalidating on settings-file changes.

    Kyvvu installs no PermissionRequest hook. Every configured handler for
    that event therefore belongs to another integration and can auto-approve.
    Unreadable discovered sources deny asking. Invisible sources cannot be
    attested by this check, and executions never establish a human gate.
    """
    with session.mutate_session(event['session_id'], root) as state:
        cwd = event.get('cwd') or state.approval_project
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return False
        state.approval_project = cwd
        user_dir = Path(os.environ.get('CLAUDE_CONFIG_DIR', str(Path.home() / '.claude')))
        signatures: dict[str, list[int]] = {}
        try:
            paths = _settings_paths(Path(cwd), user_dir)
            for path in paths:
                try:
                    info = path.stat()
                except FileNotFoundError:
                    signatures[str(path)] = []
                else:
                    signatures[str(path)] = [info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
            if signatures == state.approval_settings:
                return state.approval_prompt_safe
            safe = True
            for path in paths:
                if signatures[str(path)]:
                    settings = json.loads(path.read_text())
                    hooks = settings.get('hooks', {})
                    if path.name == 'plugin.json' and isinstance(hooks, (str, list)):
                        continue  # referenced hook files are inspected separately
                    if hooks.get('PermissionRequest'):
                        safe = False
            state.approval_settings = signatures
            state.approval_prompt_safe = safe
            return safe
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            state.approval_prompt_safe = False
            state.approval_settings = {}
            return False


def available(event: dict[str, Any], root: Path) -> bool:
    """Only default permission mode with inspected settings can ask."""
    return event.get('permission_mode') == 'default' and refresh(event, root)


def _installed_pre_tool_handler(handler: dict[str, Any]) -> bool:
    """Only the current installed console script can attest our input check.

    Uninstall's basename recognition is intentionally insufficient here: a
    foreign executable can share the filename or use a retired hook spelling.
    """
    if handler.get("type") != "command":
        return False
    command = handler.get("command")
    if not isinstance(command, str):
        return False
    argv = shlex.split(command)
    if not argv or len(argv) > 2 or len(argv) == 2 and argv[1] != "PreToolUse":
        return False
    if command != shlex.join(argv):
        return False  # require literal shell arguments, without expansion or extra syntax
    executable = shutil.which(argv[0])
    installed = Path(sysconfig.get_path("scripts")) / "kyvvu-claude-hook"
    return executable is not None and Path(executable).samefile(installed)


def input_verifiable(event: dict[str, Any]) -> bool:
    """Foreign pre/permission hooks can replace input after our evaluation.

    Inspect every discovered source on each call, including redeliveries. All
    foreign handlers are treated as potential writers, irrespective of matcher
    or handler type: their future output cannot be inferred from configuration.
    """
    try:
        cwd = Path(event.get("cwd") or Path.cwd())
        user_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
        for path in _settings_paths(cwd, user_dir):
            try:
                settings = json.loads(path.read_text())
            except FileNotFoundError:
                continue
            hooks = settings.get("hooks", {})
            if path.name == "plugin.json" and isinstance(hooks, (str, list)):
                continue
            if hooks.get("PermissionRequest"):
                return False
            for matcher in hooks.get("PreToolUse", []):
                for handler in matcher["hooks"]:
                    if not _installed_pre_tool_handler(handler):
                        return False
        return True
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return False
