# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Replay protection: per-session dedup and a timestamp-skew window.

Two independent guards, both spec §10.3:

- A ``request_id`` or ``nonce`` already seen in the session is a replay
  (``REPLAY_DETECTED`` -32005).
- A ``timestamp`` further from the Guardian's clock than the skew window in
  either direction is stale (``TIMESTAMP_OUT_OF_WINDOW`` -32006).

State is per session and in-memory, which is all a single-process local
Guardian needs. ``system/ping`` is never routed through here (it is exempt from
signature and chain, and liveness probes repeat by design).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode

# Spec default skew window: 5 minutes, in milliseconds.
DEFAULT_SKEW_WINDOW_MS = 300_000


@dataclass
class _SessionSeen:
    """The identifiers already seen within one session."""

    request_ids: set[str] = field(default_factory=set)
    nonces: set[str] = field(default_factory=set)


class ReplayGuard:
    """Per-session replay and freshness checks.

    Attributes:
        skew_window_ms: Maximum tolerated clock skew in milliseconds.
    """

    def __init__(self, skew_window_ms: int = DEFAULT_SKEW_WINDOW_MS) -> None:
        """Build a guard.

        Args:
            skew_window_ms: Tolerated skew in ms (either direction).
        """
        self.skew_window_ms = skew_window_ms
        self._seen: dict[str, _SessionSeen] = {}

    def check_and_record(self, session_id: str, request_id: str, nonce: str | None, timestamp: str) -> None:
        """Reject a replayed or stale request, else record its ids.

        Args:
            session_id: The session the request belongs to.
            request_id: The envelope's ``request_id`` (deduplicated).
            nonce: The envelope's optional ``nonce`` (deduplicated when present).
            timestamp: The envelope's ISO-8601 ``timestamp`` (freshness-checked).

        Raises:
            AcsError: ``TIMESTAMP_OUT_OF_WINDOW`` if stale;
                ``REPLAY_DETECTED`` if the request_id or nonce repeats.
        """
        self._check_timestamp(timestamp)
        seen = self._seen.setdefault(session_id, _SessionSeen())
        if request_id in seen.request_ids:
            raise AcsError(AcsErrorCode.REPLAY_DETECTED, f"request_id {request_id!r} already seen")
        if nonce and nonce in seen.nonces:
            raise AcsError(AcsErrorCode.REPLAY_DETECTED, f"nonce {nonce!r} already seen")
        seen.request_ids.add(request_id)
        if nonce:
            seen.nonces.add(nonce)

    def forget(self, session_id: str) -> None:
        """Drop everything remembered for a closed session.

        Called when the session ends, so a long-running Guardian holds state
        only for the sessions still open. Forgetting an unknown session is a
        no-op, so a repeated close ends in the same state.

        Args:
            session_id: The session that has closed.
        """
        self._seen.pop(session_id, None)

    def _check_timestamp(self, timestamp: str) -> None:
        """Reject a timestamp outside the skew window.

        A missing or unparseable timestamp is rejected (the envelope schema
        requires a well-formed ``date-time``, but freshness is enforced here
        rather than trusting the schema's format check).
        """
        parsed = _parse_iso8601(timestamp)
        if parsed is None:
            raise AcsError(AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW, "timestamp missing or unparseable")
        now_ms = time.time() * 1000.0
        ts_ms = parsed.timestamp() * 1000.0
        if abs(now_ms - ts_ms) > self.skew_window_ms:
            raise AcsError(AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW, "timestamp outside skew window")


def _parse_iso8601(value: str) -> datetime | None:
    """Parse an ISO-8601 timestamp, tolerating a trailing ``Z``.

    Args:
        value: The timestamp string.

    Returns:
        A timezone-aware :class:`datetime`, or ``None`` if unparseable. A naive
        parse is assumed UTC.
    """
    if not value:
        return None
    candidate = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed
