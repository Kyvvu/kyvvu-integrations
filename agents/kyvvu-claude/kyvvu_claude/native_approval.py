"""Conservatively restrict native prompts; never prove a human answered."""

from __future__ import annotations

import json
import re
import os
import shlex
import shutil
import sysconfig
import sys
from pathlib import Path
from typing import Any

import yaml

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


def _frontmatter_paths(root: Path) -> list[Path]:
    return [*sorted((root / "skills").glob("**/SKILL.md")), *sorted((root / "agents").glob("**/*.md"))]


def _base_settings_paths(cwd: Path, user_dir: Path) -> list[Path]:
    managed = _managed_directory()
    return [
        user_dir / "settings.json",
        *(root / ".claude" / name for root in sorted(_project_roots(cwd))
          for name in ("settings.json", "settings.local.json")),
        managed / "managed-settings.json",
        *(path for path in sorted(_children(managed / "managed-settings.d"))
          if path.suffix == ".json" and not path.name.startswith(".")),
    ]


def _plugin_paths(user_dir: Path, cwd: Path, settings_paths: list[Path]) -> list[Path]:
    enabled: dict[str, bool] = {}
    for path in settings_paths:
        try:
            enabled.update(json.loads(path.read_text()).get("enabledPlugins", {}))
        except FileNotFoundError:
            continue
    registry = user_dir / "plugins/installed_plugins.json"
    paths = [registry]
    try:
        plugins = json.loads(registry.read_text())["plugins"]
    except FileNotFoundError:
        plugins = {}
    projects = _project_roots(cwd)
    roots = {
        Path(entry["installPath"]) for name, entries in plugins.items() if enabled.get(name) is True
        for entry in entries if entry.get("scope", "user") == "user"
        or Path(entry.get("projectPath", "")) in projects
    }
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        roots.add(Path(os.environ["CLAUDE_PLUGIN_ROOT"]))
    for root in sorted(roots):
        paths.append(root / "hooks/hooks.json")
        paths.extend(_frontmatter_paths(root))
        manifest = root / ".claude-plugin/plugin.json"
        paths.append(manifest)
        try:
            config = json.loads(manifest.read_text())
        except FileNotFoundError:
            continue
        hooks = config.get("hooks", [])
        for hook in hooks if isinstance(hooks, list) else [hooks]:
            if isinstance(hook, str):
                referenced = root / hook.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                referenced.stat()
                paths.append(referenced)
            elif not isinstance(hook, dict):
                raise ValueError("invalid plugin hooks")
        for field in ("skills", "agents"):
            declared = config.get(field, [])
            for value in declared if isinstance(declared, list) else [declared]:
                source = root / value.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                source.stat()
                paths.extend(sorted(source.glob("**/*.md")) if source.is_dir() else [source])
    return paths


def _settings_paths(cwd: Path, user_dir: Path) -> list[Path]:
    paths = _base_settings_paths(cwd, user_dir)
    return [*paths, *_plugin_paths(user_dir, cwd, paths), *_frontmatter_paths(user_dir),
            *(path for root in sorted(_project_roots(cwd)) for path in _frontmatter_paths(root / ".claude"))]


def _hook_maps(path: Path) -> list[dict[str, Any]]:
    text = path.read_text()
    if path.suffix == ".md":
        if not text.startswith("---\n"):
            return []
        settings = yaml.safe_load(text.split("---", 2)[1]) or {}
    else:
        settings = json.loads(text)
    hooks = settings.get("hooks", {})
    if isinstance(hooks, str):
        return []  # referenced files are inspected separately
    if isinstance(hooks, list):
        return [hook for hook in hooks if isinstance(hook, dict)]
    return [hooks]


def _matches(entry: dict[str, Any], tool: str) -> bool:
    matcher = entry.get("matcher")
    if not matcher or matcher == "*" or not isinstance(matcher, str):
        return True
    try:
        return re.search(matcher, tool) is not None
    except re.error:
        return True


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
            signatures['tool:' + str(event.get('tool_name', ''))] = []
            if signatures == state.approval_settings:
                return state.approval_prompt_safe
            safe = True
            for path in paths:
                if signatures[str(path)]:
                    for hooks in _hook_maps(path):
                        if any(_matches(entry, str(event.get('tool_name', ''))) for entry in
                               hooks.get('PermissionRequest', [])):
                            safe = False
            state.approval_settings = signatures
            state.approval_prompt_safe = safe
            return safe
        except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError):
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
    """Refuse foreign writers whose matcher can apply to this tool.

    Frontmatter hooks are conservatively considered active: the hook payload
    does not attest which skill or subagent definitions are currently loaded.
    """
    try:
        cwd = Path(event.get("cwd") or Path.cwd())
        user_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
        for path in _settings_paths(cwd, user_dir):
            try:
                maps = _hook_maps(path)
            except FileNotFoundError:
                continue
            for hooks in maps:
                for name in ("PreToolUse", "PermissionRequest"):
                    for entry in hooks.get(name, []):
                        if _matches(entry, str(event.get("tool_name", ""))):
                            for handler in entry["hooks"]:
                                if name == "PermissionRequest" or not _installed_pre_tool_handler(handler):
                                    return False
        return True
    except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError):
        return False
