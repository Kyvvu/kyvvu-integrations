"""Conservatively restrict native prompts; never prove a human answered."""

from __future__ import annotations

import json
import re
import os
import shlex
import shutil
import sysconfig
import sys
from contextlib import contextmanager
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from kyvvu_claude import session


@dataclass(frozen=True)
class HookSource:
    path: Path
    plugin: str = ""
    identity: str = ""

    @property
    def key(self) -> str:
        return str(self.path) + (":" + self.plugin if self.plugin else "")


class SourceInspectionError(ValueError):
    """Retain source identity without retaining exception text or file contents."""

    def __init__(self, source: HookSource):
        super().__init__(str(source.path))
        self.source = source


@contextmanager
def _inspecting(source: HookSource) -> Iterator[None]:
    try:
        yield
    except (FileNotFoundError, SourceInspectionError):
        raise
    except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError) as exc:
        raise SourceInspectionError(source) from exc


def _read_json(path: Path, identity: str = "") -> dict[str, Any]:
    with _inspecting(HookSource(path, identity=identity)):
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError("expected a settings object")
        return dict(value)


def _required_path(path: Path, identity: str = "") -> None:
    try:
        with _inspecting(HookSource(path, identity=identity)):
            path.stat()
    except FileNotFoundError as exc:
        raise SourceInspectionError(HookSource(path, identity=identity)) from exc


def _marketplace_source(user_dir: Path, identity: str) -> HookSource:
    name, separator, marketplace = identity.rpartition("@")
    if not separator:
        raise ValueError("plugin marketplace identity is missing")
    registry = user_dir / "plugins/known_marketplaces.json"
    try:
        known = _read_json(registry)
    except FileNotFoundError:
        known = {}
    with _inspecting(HookSource(registry)):
        location = known.get(marketplace, {}).get("installLocation")
    root = Path(location) if location else user_dir / "plugins/marketplaces" / marketplace
    # Installed entries are required evidence, unlike optional settings files.
    source = HookSource(root / ".claude-plugin/marketplace.json", name, identity)
    _required_path(source.path, identity)
    _source_config(source)
    return source


def _source_config(source: HookSource) -> dict[str, Any]:
    with _inspecting(source):
        text = source.path.read_text()
        if source.path.suffix == ".md":
            if not text.startswith("---\n"):
                return {}
            settings = yaml.safe_load(text.split("---", 2)[1]) or {}
        else:
            settings = json.loads(text)
        if source.plugin:
            entries = [entry for entry in settings["plugins"] if entry["name"] == source.plugin]
            if len(entries) != 1:
                raise ValueError("marketplace entry is missing or ambiguous")
            return dict(entries[0])
        return dict(settings)


def _managed_directory() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if sys.platform == "win32":
        return Path("C:/Program Files/ClaudeCode")
    return Path("/etc/claude-code")


def _children(directory: Path) -> list[Path]:
    try:
        with _inspecting(HookSource(directory)):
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
    with _inspecting(HookSource(root)):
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


def _plugin_paths(user_dir: Path, cwd: Path, settings_paths: list[Path]) -> list[HookSource]:
    enabled: dict[str, bool] = {}
    for path in settings_paths:
        try:
            with _inspecting(HookSource(path)):
                enabled.update(_read_json(path).get("enabledPlugins", {}))
        except FileNotFoundError:
            continue
    registry = user_dir / "plugins/installed_plugins.json"
    paths = [HookSource(registry)]
    try:
        with _inspecting(HookSource(registry)):
            plugins = _read_json(registry)["plugins"]
            if not isinstance(plugins, dict):
                raise ValueError("expected a plugin registry")
    except FileNotFoundError:
        plugins = {}
    projects = _project_roots(cwd)
    roots: dict[Path, str] = {}
    components: dict[Path, list[dict[str, Any]]] = {}
    with _inspecting(HookSource(registry)):
        for name, entries in plugins.items():
            applicable = [entry for entry in entries if entry.get("scope", "user") == "user"
                          or Path(entry.get("projectPath", "")) in projects]
            if enabled.get(name) is not True or not applicable:
                continue
            source = _marketplace_source(user_dir, name)
            paths.append(source)
            config = _source_config(source)
            # Unsupported entry forms cannot establish a complete hook inventory.
            if "hooks" in config and not isinstance(config["hooks"], dict):
                raise SourceInspectionError(source)
            for entry in applicable:
                root = Path(entry["installPath"])
                roots[root] = name
                components.setdefault(root, []).append(config)
    if os.environ.get("CLAUDE_PLUGIN_ROOT"):
        roots.setdefault(Path(os.environ["CLAUDE_PLUGIN_ROOT"]), "unregistered plugin")
    for root in sorted(roots):
        identity = roots[root]
        paths.append(HookSource(root / "hooks/hooks.json", identity=identity))
        paths.extend(HookSource(path, identity=identity) for path in _frontmatter_paths(root))
        manifest = root / ".claude-plugin/plugin.json"
        paths.append(HookSource(manifest, identity=identity))
        configs = list(components.get(root, []))
        try:
            configs.append(_read_json(manifest, identity))
        except FileNotFoundError:
            pass
        for config in configs:
            hooks = config.get("hooks", [])
            for hook in hooks if isinstance(hooks, list) else [hooks]:
                if isinstance(hook, str):
                    referenced = root / hook.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                    _required_path(referenced, identity)
                    paths.append(HookSource(referenced, identity=identity))
                elif not isinstance(hook, dict):
                    raise SourceInspectionError(HookSource(manifest, identity=identity))
            for field in ("skills", "agents"):
                declared = config.get(field, [])
                for value in declared if isinstance(declared, list) else [declared]:
                    source = root / value.replace("${CLAUDE_PLUGIN_ROOT}", str(root))
                    _required_path(source, identity)
                    declared_paths = sorted(source.glob("**/*.md")) if source.is_dir() else [source]
                    paths.extend(HookSource(path, identity=identity) for path in declared_paths)
    return paths


def _settings_paths(cwd: Path, user_dir: Path) -> list[HookSource]:
    paths = _base_settings_paths(cwd, user_dir)
    return [*(HookSource(path) for path in paths), *_plugin_paths(user_dir, cwd, paths),
            *(HookSource(path) for path in _frontmatter_paths(user_dir)),
            *(HookSource(path) for root in sorted(_project_roots(cwd))
              for path in _frontmatter_paths(root / ".claude"))]


def _hook_maps(source: HookSource) -> list[dict[str, Any]]:
    settings = _source_config(source)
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
    if re.fullmatch(r"[A-Za-z0-9_ ,|\-]+", matcher):
        names = [name.strip() for name in re.split(r"[,|]", matcher)]
        return not all(names) or tool in names
    # Python and JavaScript share this conservative regex subset. Anything
    # with engine-specific groups, escapes or set syntax remains applicable.
    if (any(char.isspace() and char != " " for char in matcher)
            or "(?" in matcher or re.search(r"\\[A-Za-z0-9]", matcher)
            or any(token in matcher for token in ("&&", "--", "++", "*+", "?+", "{", "}"))
            or not re.fullmatch(r"[A-Za-z0-9_.:\-]+", tool)):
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
                    info = path.path.stat()
                except FileNotFoundError:
                    signatures[path.key] = []
                else:
                    signatures[path.key] = [info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]
            signatures['tool:' + str(event.get('tool_name', ''))] = []
            if signatures == state.approval_settings:
                return state.approval_prompt_safe
            safe = True
            for path in paths:
                if signatures[path.key]:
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
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    if not argv or len(argv) > 2 or len(argv) == 2 and argv[1] != "PreToolUse":
        return False
    if command != shlex.join(argv):
        return False  # require literal shell arguments, without expansion or extra syntax
    executable = shutil.which(argv[0])
    installed = Path(sysconfig.get_path("scripts")) / "kyvvu-claude-hook"
    return executable is not None and Path(executable).samefile(installed)


def _short_text(value: str, limit: int = 80) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _command_summary(value: object) -> str:
    """Show a bounded command identity; omit assignments and argument values.

    Interpreter script paths and option names help locate the handler. Other
    positional values, URLs, shell bodies and malformed quoting are omitted.
    """
    if not isinstance(value, str):
        return "[non-command handler]"
    try:
        argv = shlex.split(value)
    except ValueError:
        return "[unparseable command]"
    result: list[str] = []
    executable = False
    script_expected = False
    for token in argv:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token):
            continue
        is_executable = not executable
        executable = True
        if len(token) > 80:
            result.append("[long argument]")
            script_expected = False
        elif is_executable:
            result.append(token if re.fullmatch(r"[A-Za-z0-9_./~+\-]+", token) else "[redacted]")
            executable = Path(token).name != "env"
            script_expected = re.fullmatch(r"(?:ba|z|da)?sh|python[0-9.]*|node|ruby|perl", Path(token).name) is not None
        elif script_expected and re.fullmatch(r"[A-Za-z0-9_./~+\-]+\.(?:py|sh|js|mjs|cjs|rb|pl)", token):
            result.append(token)
            script_expected = False
        elif token.startswith("-") and re.fullmatch(r"--?[A-Za-z0-9_-]+(?:=.*)?", token):
            option, separator, _ = token.partition("=")
            result.append(option + ("=[redacted]" if separator else ""))
            script_expected = False
        elif token in {"PreToolUse", "PermissionRequest"}:
            result.append(token)
            script_expected = False
        else:
            result.append("[redacted]")
            script_expected = False
        if len(result) == 8:
            result.append("…")
            break
    return " ".join(result)[:200] or "[empty command]"


def input_conflicts(event: dict[str, Any]) -> list[dict[str, str]]:
    """Inventory every applicable writer, retaining only safe diagnostic data."""
    conflicts: list[dict[str, str]] = []
    source = HookSource(Path.cwd())
    try:
        source = HookSource(Path(event.get("cwd") or source.path))
        user_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
        paths = _settings_paths(source.path, user_dir)
        for source in dict.fromkeys(paths):
            try:
                maps = _hook_maps(source)
            except FileNotFoundError:
                continue
            with _inspecting(source):
                for hooks in maps:
                    for name in ("PreToolUse", "PermissionRequest"):
                        for entry in hooks.get(name, []):
                            if not _matches(entry, str(event.get("tool_name", ""))):
                                continue
                            for handler in entry["hooks"]:
                                if name == "PreToolUse" and _installed_pre_tool_handler(handler):
                                    continue
                                conflicts.append({
                                    "source": str(source.path), "plugin": source.identity,
                                    "event": name, "matcher": _short_text(str(entry.get("matcher") or "*")),
                                    "command": _command_summary(handler.get("command")), "status": "conflict",
                                })
    except (OSError, ValueError, AttributeError, KeyError, TypeError, yaml.YAMLError) as exc:
        if isinstance(exc, SourceInspectionError):
            source = exc.source
        elif isinstance(exc, OSError) and exc.filename:
            source = HookSource(Path(exc.filename))
        conflicts.append({"source": str(source.path), "plugin": source.identity, "event": "", "matcher": "",
                          "command": "", "status": "unreadable"})
    return conflicts


def input_denial_reason(conflicts: list[dict[str, str]]) -> str:
    """Keep the transcript short while the task retains the full inventory."""
    hooks: list[str] = []
    unreadable: list[str] = []
    for conflict in conflicts[:3]:
        source = conflict["source"]
        if conflict["plugin"]:
            source += " (plugin " + conflict["plugin"] + ")"
        if conflict["status"] == "unreadable":
            unreadable.append(source)
        else:
            hooks.append(f'{source}: {conflict["event"]} matcher={conflict["matcher"]} command={conflict["command"]}')
    more = [f"+{len(conflicts) - 3} more"] if len(conflicts) > 3 else []
    parts = []
    if hooks:
        parts.append("Conflicting hooks: " + "; ".join(hooks + (more if not unreadable else [])) + ".")
    if unreadable:
        parts.append("Unreadable hook settings: " + "; ".join(unreadable + more) + ".")
    reason = "Tool input is unverifiable. " + " ".join(parts) + " "
    if any(re.search(r"(?:^|/)kyvvu-claude-hook(?: |$)", item["command"]) for item in conflicts):
        reason += "For stale Kyvvu hooks, run `kyvvu-claude setup --repair`. "
    remove = "Remove or disable the hook, or narrow its matcher so it does not match this tool"
    fix = "Fix the settings file so Claude Code and Kyvvu can read it"
    restart = "run Kyvvu in monitor mode. Then restart the Claude Code session."
    if hooks and unreadable:
        return reason + f"{remove}. {fix}. Or {restart}"
    if hooks:
        return reason + f"{remove}; or {restart}"
    return reason + f"{fix}, or {restart}"


def input_verifiable(event: dict[str, Any]) -> bool:
    """Refuse foreign writers whose matcher can apply to this tool."""
    return not input_conflicts(event)
