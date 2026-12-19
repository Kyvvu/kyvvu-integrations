# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS SessionContext audit chain (spec §8.2).

Each content-bearing step appends a :class:`ContextEntry`. The entry's
``entry_hash`` commits to the entry's content and the entire prior chain:

    entry_hash = SHA-256( JCS(entry \\ {entry_hash, previous_hash}) || prev_bytes )

where ``prev_bytes`` is the raw 32-byte decoding of ``previous_hash`` (or the
empty byte string for the first entry). The rolling head is emitted as
``chain_hash`` on every signed response.

This chain is DELIBERATELY SEPARATE from the engine's ``chain_entry_hash``
(platform audit). Neither is derived from the other; this module must never
import the engine. A client may submit its view of the head in
``metadata.session_state.chain_hash``; if it disagrees with the Guardian's head
*before* the new entry, that is ``CHAIN_MISMATCH`` (-32007).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode


@dataclass
class ContextEntry:
    """One append-only entry in a session's audit chain.

    Attributes:
        entry_id: Identifier unique within the session: the originating request_id.
        step_id: The originating request_id.
        step_type: The originating method name.
        request_hash: SHA-256 of JCS(params) of the originating request.
        timestamp: ISO-8601 time the entry was written.
        previous_hash: The prior entry's ``entry_hash``, or ``None`` for the
            first entry in the session.
        entry_hash: The computed commitment (filled by :meth:`compute`).
    """

    entry_id: str
    step_id: str
    step_type: str
    request_hash: str | None = None
    timestamp: str | None = None
    previous_hash: str | None = None
    entry_hash: str = ""

    def _content(self) -> dict[str, Any]:
        """The hashed content: this entry minus entry_hash/previous_hash.

        Only fields that are present are included (matching the schema's
        "included when present" language for the optional fields).
        """
        content: dict[str, Any] = {
            "entry_id": self.entry_id,
            "step_id": self.step_id,
            "step_type": self.step_type,
        }
        if self.request_hash is not None:
            content["request_hash"] = self.request_hash
        if self.timestamp is not None:
            content["timestamp"] = self.timestamp
        return content

    def compute(self) -> str:
        """Compute and set ``entry_hash`` from the content and prior hash.

        Returns:
            The lowercase-hex ``entry_hash``.
        """
        content_bytes = canonicalize(self._content())
        if self.previous_hash:
            prev_bytes = bytes.fromhex(self.previous_hash)
        else:
            prev_bytes = b""
        digest = hashlib.sha256(content_bytes + prev_bytes).hexdigest()
        self.entry_hash = digest
        return digest


def request_hash(params: dict[str, Any]) -> str:
    """SHA-256 (lowercase hex) of the JCS canonicalisation of a request's params.

    Args:
        params: The request envelope's ``params`` object.

    Returns:
        The lowercase-hex digest.
    """
    return hashlib.sha256(canonicalize(params)).hexdigest()


class SessionChain:
    """The per-session chain head and the appender that advances it."""

    def __init__(self) -> None:
        self._heads: dict[str, str | None] = {}
        self._counts: dict[str, int] = {}

    def head(self, session_id: str) -> str | None:
        """The current chain head for a session, or ``None`` if none yet."""
        return self._heads.get(session_id)

    def forget(self, session_id: str) -> None:
        """Drop a closed session's head and entry count.

        Forgetting an unknown session is a no-op, so a repeated close ends in
        the same state.

        Args:
            session_id: The session that has closed.
        """
        self._heads.pop(session_id, None)
        self._counts.pop(session_id, None)

    def verify_client_head(self, session_id: str, client_head: str | None) -> None:
        """Cross-check a client-submitted head against the Guardian's.

        Called with ``metadata.session_state.chain_hash`` when a client sends
        one. A mismatch against the Guardian's current head (the head *before*
        this step is appended) is a rewritten or forked chain.

        Args:
            session_id: The session.
            client_head: The client's claimed head, or ``None`` to skip.

        Raises:
            AcsError: ``CHAIN_MISMATCH`` if the claim disagrees with the head.
        """
        if client_head is None:
            return
        current = self._heads.get(session_id)
        if current is None:
            # No entries yet: the client cannot have a head. Treat a non-null
            # claim as a mismatch.
            raise AcsError(AcsErrorCode.CHAIN_MISMATCH, "client submitted a chain_hash before any entry")
        if client_head != current:
            raise AcsError(AcsErrorCode.CHAIN_MISMATCH, "submitted chain_hash does not match Guardian head")

    def append(
        self,
        session_id: str,
        step_id: str,
        step_type: str,
        params: dict[str, Any],
        timestamp: str | None,
    ) -> ContextEntry:
        """Build, hash and append a :class:`ContextEntry`, advancing the head.

        Args:
            session_id: The session the entry belongs to.
            step_id: The originating request_id.
            step_type: The originating method name.
            params: The request's ``params`` (for ``request_hash``).
            timestamp: ISO-8601 time to record (or ``None``).

        Returns:
            The appended entry, with ``entry_hash`` computed and set.
        """
        count = self._counts.get(session_id, 0)
        entry = ContextEntry(
            # The request id: unique within the session (a repeat is a replay)
            # and known to an observer, who can then recompute the chain.
            entry_id=step_id,
            step_id=step_id,
            step_type=step_type,
            request_hash=request_hash(params),
            timestamp=timestamp,
            previous_hash=self._heads.get(session_id),
        )
        entry.compute()
        self._heads[session_id] = entry.entry_hash
        self._counts[session_id] = count + 1
        return entry
