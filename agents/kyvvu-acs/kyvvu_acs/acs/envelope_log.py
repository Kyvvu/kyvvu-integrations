# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Append-only JSONL writers for the reference inspector.

Two files under ``<root>/.acs/`` (exact names, one JSON object per line):

- ``envelopes.jsonl`` — the request/response pair for every handled call.
- ``session-context.jsonl`` — one line per appended :class:`ContextEntry`.

The reference Guardian's inspector reads these names, so they are fixed. The
root directory comes from ``Settings``; this is one of the few modules allowed
to touch the filesystem.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from kyvvu_acs.acs.chain import ContextEntry

_DIR_NAME = ".acs"
_ENVELOPES = "envelopes.jsonl"
_SESSION_CONTEXT = "session-context.jsonl"


class EnvelopeLog:
    """Append-only writer for the two ``.acs`` logs."""

    def __init__(self, root: Path | str) -> None:
        """Build a log rooted at *root*.

        Args:
            root: Directory under which ``.acs/`` is created lazily on first
                write.
        """
        self._dir = Path(root) / _DIR_NAME

    @property
    def directory(self) -> Path:
        """The ``.acs`` directory path (created lazily)."""
        return self._dir

    def _append(self, filename: str, obj: dict[str, Any]) -> None:
        """Append one JSON object as a line to a file under ``.acs``."""
        self._dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps(obj, separators=(",", ":"), sort_keys=True)
        with (self._dir / filename).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def record_envelope(self, request: dict[str, Any], response: dict[str, Any]) -> None:
        """Append a request/response pair to ``envelopes.jsonl``.

        Args:
            request: The incoming request envelope.
            response: The response envelope the Guardian returned.
        """
        self._append(_ENVELOPES, {"request": request, "response": response})

    def record_substitution(
        self, session_id: str, request_id: str, original: str, substituted: str, reason: str
    ) -> None:
        """Append a decision substitution to ``envelopes.jsonl`` (§9.2).

        When the Guardian would ``ask`` but the client cannot approve, the
        answer is substituted with ``deny``; §9.2 requires that be recorded.

        Args:
            session_id: The session the hook belonged to.
            request_id: The request whose decision was substituted.
            original: The decision the Guardian produced (``"ask"``).
            substituted: The decision sent instead (``"deny"``).
            reason: Why the substitution happened.
        """
        self._append(_ENVELOPES, {
            "substitution": {
                "session_id": session_id,
                "request_id": request_id,
                "original": original,
                "substituted": substituted,
                "reason": reason,
            }
        })

    def record_context_entry(self, session_id: str, entry: ContextEntry) -> None:
        """Append a :class:`ContextEntry` to ``session-context.jsonl``.

        Args:
            session_id: The session the entry belongs to.
            entry: The appended context entry.
        """
        payload = {"session_id": session_id, **asdict(entry)}
        self._append(_SESSION_CONTEXT, payload)
