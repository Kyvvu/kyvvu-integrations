# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Runtime settings for the ACS Guardian — the one module that reads the environment.

:class:`Settings` carries both the wire-layer inputs and the Kyvvu policy
sources, and knows how to build a :class:`~kyvvu_acs.acs.config.WireConfig` from
the wire-layer subset. The CLI overrides fields on top of :meth:`from_env`.
"""

from __future__ import annotations

import getpass
import json
import os
import tempfile
import platform
from dataclasses import dataclass, field
from pathlib import Path

from kyvvu_acs.acs.config import (
    DEFAULT_APPROVER_TIMEOUT_SECONDS,
    DEFAULT_SKEW_WINDOW_MS,
    DEFAULT_TIMEOUT_MS,
    OnDecisionFailure,
    WireConfig,
)


def parse_hmac_secrets(raw: str) -> dict[str, bytes]:
    """Parse ``KV_ACS_HMAC_SECRETS`` (comma-separated ``key_id=hex`` pairs).

    A malformed entry RAISES rather than being skipped silently: an unusable
    secret that never resolves would make every signed request fail with
    ``-32004`` and no explanation.

    Args:
        raw: The raw environment value.

    Returns:
        A ``key_id -> secret bytes`` map (empty when *raw* is empty).

    Raises:
        ValueError: On an entry with no ``=``, an empty key_id or value, or a
            value that is not valid hex.
    """
    secrets: dict[str, bytes] = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "=" not in pair:
            raise ValueError(f"malformed KV_ACS_HMAC_SECRETS entry {pair!r}: expected key_id=hexsecret")
        key_id, _, hexval = pair.partition("=")
        key_id = key_id.strip()
        hexval = hexval.strip()
        if not key_id or not hexval:
            raise ValueError(f"malformed KV_ACS_HMAC_SECRETS entry {pair!r}: empty key_id or secret")
        try:
            secrets[key_id] = bytes.fromhex(hexval)
        except ValueError as exc:
            raise ValueError(f"malformed KV_ACS_HMAC_SECRETS entry {pair!r}: {exc}") from exc
    return secrets


CONFIG_FILE = Path.home() / ".kyvvu" / "integrations" / "acs" / "config.json"


def save_credentials(api_key: str, api_url: str, agent_key: str | None = None) -> None:
    """Store setup credentials privately for later Guardian runs."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=CONFIG_FILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"api_key": api_key, "api_url": api_url, "agent_key": agent_key or _default_agent_key()}, stream)
        os.replace(temporary, CONFIG_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


# Platform default, mirroring kyvvu-claude's ``Config.api_url``.
DEFAULT_API_URL = "https://platform.kyvvu.com"


def _default_agent_key() -> str:
    """Generate a stable agent key from hostname and username.

    Mirrors ``kyvvu_claude.config._default_agent_key`` with an ``acs-`` prefix,
    so the Guardian can self-register and fetch its policies from the platform
    on an API key alone — no ``--agent-key`` required.
    """
    hostname = platform.node().split(".")[0].lower()
    username = getpass.getuser().lower()
    return f"acs-{hostname}-{username}"


@dataclass
class Settings:
    """Guardian runtime configuration (wire inputs plus Kyvvu policy sources).

    Attributes:
        host: Loopback address the Guardian binds. ACS traffic is local-only.
        port: Port for ``POST /acs``; 8787 is the ACS convention.
        on_decision_failure: What to answer when a decision cannot be produced.
        allow_unsigned: Accept unsigned envelopes and sign nothing back.
        hmac_secrets: ``key_id -> secret bytes`` for signing/verifying.
        skew_window_ms: Tolerated clock skew for replay freshness.
        default_timeout_ms: Default per-method timeout advertised at handshake.
        log_root: Directory under which ``.acs/`` logs are written.
        approver_capable: Whether the Guardian can resolve an ``ask`` (``--ask``).
        approver_timeout_seconds: Seconds a human approver has to answer an ask.
        policy_file: A ``KV_POLICY_FILE``-shaped path list of manifests
            (``""`` when none).
        api_url: Kyvvu platform API URL, for the fetched-policy source.
            Defaults to ``https://platform.kyvvu.com``; overridable.
        api_key: Bearer API key, for the fetched-policy source. Its presence
            alone selects the platform source — ``agent_key`` always has a
            derived default.
        agent_key: Agent key whose assigned policies to fetch, and under which
            the agent self-registers. Defaults to ``acs-<hostname>-<user>`` so
            an API key alone is enough; ``--agent-key`` overrides it.
        environment: Deployment environment used at registration and evaluation. A set
            value wins; otherwise ``KV_ENVIRONMENT``, else ``development``.
        template_path: An optional ``--template`` overlay YAML.
    """

    host: str = "127.0.0.1"
    port: int = 8787
    on_decision_failure: OnDecisionFailure = "deny"
    allow_unsigned: bool = False
    hmac_secrets: dict[str, bytes] = field(default_factory=dict)
    skew_window_ms: int = DEFAULT_SKEW_WINDOW_MS
    default_timeout_ms: int = DEFAULT_TIMEOUT_MS
    log_root: Path = field(default_factory=Path.cwd)
    approver_capable: bool = False
    approver_timeout_seconds: int = DEFAULT_APPROVER_TIMEOUT_SECONDS
    # Policy sources (mirror kyvvu-serve). A local source outranks the platform.
    policy_file: str = ""
    api_url: str = DEFAULT_API_URL
    api_key: str | None = None
    agent_key: str = field(default_factory=_default_agent_key)
    environment: str = field(
        default_factory=lambda: os.getenv("KV_ENVIRONMENT", "development")
    )
    template_path: Path | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        """Build settings from the environment.

        Reads ``KV_ACS_HMAC_SECRETS`` (``key_id=hex`` pairs). Other fields keep
        their defaults unless the CLI overrides them.

        Raises:
            ValueError: If ``KV_ACS_HMAC_SECRETS`` is malformed.
        """
        saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8")) if CONFIG_FILE.exists() else {}
        return cls(
            hmac_secrets=parse_hmac_secrets(os.environ.get("KV_ACS_HMAC_SECRETS", "")),
            api_key=os.getenv("KV_API_KEY") or saved.get("api_key"),
            api_url=os.getenv("KV_API_URL") or saved.get("api_url", DEFAULT_API_URL),
            agent_key=os.getenv("KV_AGENT_KEY") or saved.get("agent_key") or _default_agent_key(),
        )

    def to_wire_config(self) -> WireConfig:
        """Project the wire-layer subset into a :class:`WireConfig`."""
        return WireConfig(
            host=self.host,
            port=self.port,
            on_decision_failure=self.on_decision_failure,
            allow_unsigned=self.allow_unsigned,
            hmac_secrets=self.hmac_secrets,
            skew_window_ms=self.skew_window_ms,
            default_timeout_ms=self.default_timeout_ms,
            log_root=self.log_root,
            approver_capable=self.approver_capable,
            approver_timeout_seconds=self.approver_timeout_seconds,
        )
