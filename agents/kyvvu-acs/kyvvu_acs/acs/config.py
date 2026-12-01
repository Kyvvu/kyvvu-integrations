# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Wire-layer runtime configuration.

:class:`WireConfig` carries the settings the server and the signature, replay
and handshake code read — and nothing about where policies come from. It lives
under ``acs/`` because the import guard forbids ``acs/`` from importing
``kyvvu_acs.settings`` (which carries the Kyvvu policy fields); ``settings.py``
builds a :class:`WireConfig` from the environment and the CLI flags.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# ``deny`` fails closed — the opposite of the reference Guardian's default —
# which is why the CLI announces it at startup.
OnDecisionFailure = Literal["deny", "proceed"]

# Spec default skew window: 5 minutes, in milliseconds.
DEFAULT_SKEW_WINDOW_MS = 300_000
# Default per-method decision timeout the ServerHello advertises.
DEFAULT_TIMEOUT_MS = 5_000
# Default seconds a human approver has to answer an ``ask``.
DEFAULT_APPROVER_TIMEOUT_SECONDS = 300


@dataclass
class WireConfig:
    """Wire-layer runtime configuration (no Kyvvu policy fields).

    Attributes:
        host: Loopback address the Guardian binds. ACS traffic is local-only.
        port: Port for ``POST /acs``; 8787 is the ACS convention.
        on_decision_failure: What to answer when a decision cannot be produced.
            ``deny`` fails closed; ``proceed`` lets the hook through.
        allow_unsigned: Accept unsigned envelopes and sign nothing back. The
            reference shims emit no signature, so they need this.
        hmac_secrets: ``key_id -> secret bytes`` for signing/verifying.
        skew_window_ms: Tolerated clock skew for replay freshness.
        default_timeout_ms: Default per-method timeout advertised at handshake.
        log_root: Directory under which ``.acs/`` logs are written.
        approver_capable: Whether this deployment can resolve an ``ask`` (the
            ``--ask`` flag). When off the server substitutes ``deny`` for an
            ``ask`` (§9.2); when on the ServerHello advertises a human approver.
        approver_timeout_seconds: Seconds a human approver has to answer an ask.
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
