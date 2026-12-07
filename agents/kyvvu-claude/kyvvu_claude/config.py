"""Persistent configuration at ``~/.kyvvu/integrations/claude-code/config.json``.

Stores connection details, agent registration state, and runtime preferences.
File permissions are ``0o600`` (user-only read/write); the directory is created
with ``0o700`` on first write.
"""

from __future__ import annotations

import getpass
import json
import os
import platform
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, ClassVar

from kyvvu_claude.secure_storage import secure_dir, secure_write

CONFIG_DIR = Path(os.environ.get("KYVVU_CLAUDE_CONFIG_DIR", Path.home() / ".kyvvu" / "integrations" / "claude-code"))

#: The resident sidecar's socket, bound inside :data:`CONFIG_DIR`. It is the one
#: non-regular file that directory is meant to hold (see ``secure_tree``), and
#: ``sidecar_client.sh`` names it too.
SIDECAR_SOCKET_NAME = "sidecar.sock"

CONFIG_FILE = CONFIG_DIR / "config.json"
# Where releases before the state-directory migration kept everything now under CONFIG_DIR.
LEGACY_CONFIG_DIR = Path.home() / ".kyvvu-claude"


class ConfigLoadError(ValueError):
    """A present config file cannot be trusted as runtime configuration."""


def _default_agent_key() -> str:
    """Generate a stable agent key from hostname and username."""
    hostname = platform.node().split(".")[0].lower()
    username = getpass.getuser().lower()
    return f"claude-code-{hostname}-{username}"


@dataclass
class Config:
    """Runtime configuration for kyvvu-claude.

    Attributes:
        api_url: Kyvvu API base URL (policy fetch + agent registration).
        log_location: Print (``"stdout"``), a local file path, or the platform
            (empty, the platform-mode default).
        api_key: Kyvvu API key (``KvKey-...``).
        agent_id: Assigned after registration; ``None`` means not initialized.
        agent_key: Stable identifier for this machine+user. Defaults to
            ``claude-code-<hostname>-<user>``; ``kyvvu-claude setup --agent-key`` overrides it.
        owner_id: Email of the workspace member accountable for this agent
            (EU AI Act Article 16), sent as ``owner_id`` at registration. Empty
            leaves it to the platform, which uses the API key owner's email.
        enforce: ``True`` to block violations; ``False`` for monitor-only.
        fail_mode: ``"open"`` allows service/policy unavailability; ``"closed"``
            denies those PreToolUse calls. Template mapping budget failures always deny.
        environment: Deployment environment (development/staging/production).
            A saved value wins; otherwise ``KV_ENVIRONMENT``, else ``production``
            (the decorator integration and engine default, environment selection).
        risk_classification: EU AI Act risk tier for this agent.
        session_idle_timeout_seconds: Auto-close task after idle period.
        policy_sync_interval_seconds: Removed (the session's ``kyvvu-serve``
            refreshes policies on its own schedule, per-session serving). Still
            accepted for compatibility with installs whose ``config.json``
            names it; ignored, and ``load`` names a non-default value on stderr.
        flush_threshold: Removed (the engine in the session's serve owns
            history and export; the hooks keep no journal). Accepted-but-
            ignored, as above.
        flush_interval_seconds: Removed, as ``flush_threshold``.
        enforcement_history_limit: Removed (the engine bounds the history it
            enforces over; no hook-side replay window remains). Accepted-but-
            ignored, as above.
        log_full_content: Export full tool input, output, and derived properties
            when true. When false, export input/output as byte-count
            and SHA-256 summaries, with only structural tool properties retained.
        policy_file: Local manifest path. Without an API key, an empty path
            selects this integration's packaged example. With an API key, local
            paths are ignored and only platform policies or their cache apply.
        template_file: Path to a behaviour template YAML that replaces the
            built-in ``claude-code.template.yaml``. Empty means the built-in.
            Same semantics as the client's ``KV_TEMPLATE_LOCATION``: the file
            fully replaces the built-in and is loaded once per process. The
            Claude-side pre-pass (secret classification, Bash write targets)
            still runs on top of whichever template is loaded. An unreadable or
            malformed file fails ``setup``/``set`` with the load error.
        serve_idle_exit_seconds: How long the session's ``kyvvu-serve`` runs
            without a request before stopping itself (``--idle-exit``). One
            serve runs per Claude session, and this is the safeguard for a
            session that dies without sending SessionEnd. A positive whole
            number of seconds; default one hour.
    """

    api_url: str = "https://platform.kyvvu.com"
    log_location: str = ""
    log_format: str = "kv"
    incident_location: str = ""
    incident_format: str = ""
    api_key: str = ""
    agent_id: str | None = None
    agent_key: str = field(default_factory=_default_agent_key)
    owner_id: str = ""
    enforce: bool = True
    fail_mode: str = "open"
    environment: str = field(
        default_factory=lambda: os.getenv("KV_ENVIRONMENT", "production")
    )
    risk_classification: str = "limited"
    session_idle_timeout_seconds: int = 300
    # Removed knobs of the retired hook-side journal and self-export
    # The session's ``kyvvu-serve`` owns policy sync, history
    # and export now, so nothing reads these. They stay as fields so a
    # ``config.json`` written by ``kyvvu-claude setup`` before the removal
    # still loads; ``load`` names a non-default value on stderr.
    policy_sync_interval_seconds: int = 300
    flush_threshold: int = 100
    flush_interval_seconds: int = 60
    enforcement_history_limit: int = 10000
    log_full_content: bool = False
    policy_file: str = ""
    template_file: str = ""
    serve_idle_exit_seconds: int = 3600

    #: Defaults of the removed journal/export knobs, for the ignored-value
    #: notice: only a value the user (or an older setup) actually changed is
    #: worth a line.
    _REMOVED_DEFAULTS: ClassVar[dict[str, Any]] = {
        "policy_sync_interval_seconds": 300,
        "flush_threshold": 100,
        "flush_interval_seconds": 60,
        "enforcement_history_limit": 10000,
    }

    def __post_init__(self) -> None:
        if self.fail_mode not in ("open", "closed"):
            raise ValueError("fail_mode must be 'open' or 'closed'")
        idle_exit = self.serve_idle_exit_seconds
        if isinstance(idle_exit, bool) or not isinstance(idle_exit, int) or idle_exit <= 0:
            raise ValueError("serve_idle_exit_seconds must be a positive whole number")

    @property
    def is_initialized(self) -> bool:
        """Return ``True`` if the agent has been registered."""
        return self.agent_id is not None

    @property
    def effective_policy_file(self) -> str:
        """Only local mode reads a file; otherwise the platform owns the set."""
        if self.api_key:
            return ""
        if self.policy_file:
            return self.policy_file
        from kyvvu_claude import bundled_manifest_path

        return str(bundled_manifest_path())

    @property
    def effective_log_location(self) -> str | None:
        """Resolve the effective log destination.

        Returns:
            URL string, ``"stdout"``, file path, or ``None`` (disabled).
        """
        if self.log_location in ("none", "off"):
            return None
        if self.log_location == "stdout":
            return "stdout"
        if self.log_location:
            return self.log_location
        return self.api_url  # default: same as policy source

    @property
    def effective_incident_location(self) -> str | None:
        """Resolve the effective incident destination.

        Empty inherits the trace sink (``effective_log_location``, which
        defaults to ``api_url``). Otherwise the same vocabulary as
        ``log_location`` applies.

        Returns:
            URL string, ``"stdout"``, file path, or ``None`` (disabled).
        """
        if self.incident_location in ("none", "off"):
            return None
        if self.incident_location == "stdout":
            return "stdout"
        if self.incident_location:
            return self.incident_location
        return self.effective_log_location  # default: same as trace sink

    @property
    def effective_incident_format(self) -> str:
        """Resolve the effective incident format.

        Empty inherits ``log_format``.

        Returns:
            Format string: ``"kv"``, ``"json"``, or ``"otlp"``.
        """
        return self.incident_format or self.log_format

    def masked_api_key(self) -> str:
        """Return API key with most characters masked for display."""
        key = self.api_key
        if not key:
            return "(not set)"
        if len(key) <= 10:
            return "***"
        return key[:7] + "**..." + key[-4:]


def _ensure_dir(config_dir: Path) -> None:
    """Create config directory with restricted permissions if needed."""
    secure_dir(config_dir)


def _report_removed_knobs(config: Config) -> None:
    """Name, one stderr line each, every removed knob set to its own value.

    The value is ignored; a setting that silently stops working is worse
    than one the user is told about.
    """
    for name, default in Config._REMOVED_DEFAULTS.items():
        if getattr(config, name) != default:
            print(
                f"[kyvvu] config field {name!r} is ignored: the session's "
                "kyvvu-serve owns policy sync, history and export.",
                file=sys.stderr,
            )


def load(config_dir: Path | None = None) -> Config:
    """Load config from disk; return defaults only if file is absent.

    Unknown keys are ignored (only fields of ``Config`` are applied).

    Args:
        config_dir: Override for the config directory (used in tests).

    Returns:
        Loaded or default ``Config`` instance.
    """
    config_file = (config_dir or CONFIG_DIR) / "config.json"
    try:
        raw: Any = json.loads(config_file.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("config must be a JSON object")
        known = {f.name for f in fields(Config)}
        filtered = {k: v for k, v in raw.items() if k in known}
        if not filtered:
            raise ValueError("config has no recognized fields")
        config = Config(**filtered)
        _report_removed_knobs(config)
        return config
    except FileNotFoundError as exc:
        if not config_file.is_symlink():
            return Config()
        raise ConfigLoadError(f"cannot load {config_file}: {exc}") from exc
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise ConfigLoadError(f"cannot load {config_file}: {exc}") from exc


def save(config: Config, config_dir: Path | None = None) -> None:
    """Persist config to disk atomically.

    Writes to a temporary file then replaces the target to avoid partial writes.
    Sets file permissions to ``0o600`` (user-only read/write).

    Args:
        config: The config to save.
        config_dir: Override for the config directory (used in tests).
    """
    target_dir = config_dir or CONFIG_DIR
    _ensure_dir(target_dir)
    config_file = target_dir / "config.json"
    data = json.dumps(asdict(config), indent=2)
    secure_write(config_file, data)
