"""Configuration at ``~/.kyvvu/integrations/hermes/config.json``.

The directory is created with mode 0700 and the files with mode 0600. It holds
the configuration and what ``uninstall`` needs to restore. ``plugin/`` holds what
``setup`` writes for the Hermes plugin: its settings (``plugin.json``) and the
token. ``run/`` holds what is written while Hermes runs: the socket, the lock,
the sidecar's pid and its log.
"""
from __future__ import annotations

import getpass
import json
import os
import platform
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

DEFAULT_API_URL = "https://platform.kyvvu.com"


def config_dir() -> Path:
    """The integration's own directory; ``KYVVU_HERMES_CONFIG_DIR`` overrides it."""
    override = os.environ.get("KYVVU_HERMES_CONFIG_DIR")
    return Path(override) if override else Path.home() / ".kyvvu" / "integrations" / "hermes"


class ConfigLoadError(ValueError):
    """A present configuration file cannot be read as configuration."""


def _default_agent_key() -> str:
    hostname = platform.node().split(".")[0].lower() or "host"
    return f"hermes-{hostname}-{getpass.getuser().lower()}"


@dataclass
class Config:
    """Settings of one kyvvu-hermes install.

    Attributes:
        api_url: Kyvvu platform URL.
        api_key: Kyvvu API key. Empty means local mode: policies come from
            ``policy_file`` or the packaged example and nothing is sent.
        agent_key: Stable name of this agent on the platform; derived from the
            host and user unless overridden.
        agent_id: Identifier the platform returned at registration.
        environment: Deployment environment sent with every evaluation.
        enforce: Block violations when true; record them only when false.
        fail_mode: ``open`` lets tool calls run when the sidecar cannot be
            reached, ``closed`` blocks them.
        policy_file: Local manifest. Used only without an API key; empty
            selects the packaged Hermes Safety example.
        template_file: Behavior template whose rules are tried before the built-in ones.
        log_location: Engine trace destination in local mode (``none``,
            ``stdout`` or a file path). With an API key the trace goes to the
            platform.
        log_full_content: Platform mode: send full tool input and output in
            the trace. When false they are sent as key lists and lengths.
        session_idle_seconds: How long the history of an idle session is kept.
            The sidecar also stops after this long without any event.
        external_sidecar: The sidecar is started by something else, for
            example in a container of its own. The plugin then never starts one.
        hermes_home: The Hermes home the plugin was installed into.
    """

    api_url: str = DEFAULT_API_URL
    api_key: str = ""
    agent_key: str = field(default_factory=_default_agent_key)
    agent_id: str | None = None
    environment: str = field(default_factory=lambda: os.getenv("KV_ENVIRONMENT", "production"))
    enforce: bool = True
    fail_mode: str = "open"
    policy_file: str = ""
    template_file: str = ""
    log_location: str = ""
    log_full_content: bool = False
    session_idle_seconds: int = 86400
    external_sidecar: bool = False
    hermes_home: str = ""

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


def load(directory: Path | None = None) -> Config:
    """Read the saved configuration, or defaults when none was saved."""
    path = (directory or config_dir()) / "config.json"
    if not path.exists():
        return Config()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigLoadError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigLoadError(f"{path} does not hold a configuration object")
    known = {item.name for item in fields(Config)}
    return Config(**{key: value for key, value in data.items() if key in known})


def save(config: Config, directory: Path | None = None) -> Path:
    path = (directory or config_dir()) / "config.json"
    secure_write(path, json.dumps(asdict(config), indent=2, sort_keys=True) + "\n")
    return path


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
