"""Configuration at ``~/.kyvvu/integrations/claude-desktop/config.json``.

The directory has mode 0700 and its files mode 0600. ``run/`` holds the socket,
the token and the log of the Kyvvu process.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "https://platform.kyvvu.com"
AGENT_KEY = "claude-desktop"


def config_dir() -> Path:
    """The integration's own directory; ``KYVVU_CLAUDE_DESKTOP_DIR`` overrides it."""
    override = os.environ.get("KYVVU_CLAUDE_DESKTOP_DIR")
    return Path(override) if override else Path.home() / ".kyvvu" / "integrations" / "claude-desktop"


class ConfigLoadError(ValueError):
    """A present configuration file cannot be read as configuration."""


@dataclass
class Config:
    """Settings of one kyvvu-claude-desktop install.

    Attributes:
        api_url: Kyvvu platform URL.
        api_key: API key of the agent. Empty means local mode: the trace is
            written to a file and nothing is sent.
        agent_key: Name of the agent on the platform. Every machine that Claude
            starts for this account is the same agent.
        agent_id: Identifier the platform returned at registration.
        environment: Deployment environment sent with every step.
        policy_file: Manifest for local mode; empty means no policies, so
            everything is logged and nothing is blocked.
        template_file: Behavior template whose rules are tried before the built-in ones.
        log_location: Trace destination in local mode (``none``, ``stdout`` or
            a file path); empty selects ``trace.jsonl`` in the configuration directory.
        fail_mode: What happens to a tool call that cannot be checked, because the
            Kyvvu process or the policies are not available: ``open`` lets it run,
            ``closed`` refuses it.
        idle_seconds: The Kyvvu process stops after this long without an event.
    """

    api_url: str = DEFAULT_API_URL
    api_key: str = ""
    agent_key: str = AGENT_KEY
    agent_id: str | None = None
    environment: str = field(default_factory=lambda: os.getenv("KV_ENVIRONMENT", "production"))
    policy_file: str = ""
    template_file: str = ""
    log_location: str = ""
    fail_mode: str = "open"
    idle_seconds: int = 86400

    @property
    def local(self) -> bool:
        return not self.api_key


def secure_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def secure_write(path: Path, text: str) -> None:
    """Write a file readable by its owner only, replacing it atomically."""
    secure_dir(path.parent)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def read_object(path: Path) -> dict[str, Any]:
    """Read a JSON object, or raise :class:`ConfigLoadError`."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigLoadError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigLoadError(f"{path} does not hold a JSON object")
    return data


def load(directory: Path | None = None) -> Config:
    """Read the saved configuration, or defaults when none was saved."""
    path = (directory or config_dir()) / "config.json"
    if not path.exists():
        return Config()
    known = {item.name for item in fields(Config)}
    return Config(**{key: value for key, value in read_object(path).items() if key in known})


def save(config: Config, directory: Path | None = None) -> Path:
    path = (directory or config_dir()) / "config.json"
    secure_write(path, json.dumps(asdict(config), indent=2, sort_keys=True) + "\n")
    return path
