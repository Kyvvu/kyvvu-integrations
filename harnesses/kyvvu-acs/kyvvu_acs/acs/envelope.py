# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""JSON-RPC 2.0 framing and the ACS error registry.

Two shapes cross the wire: a request envelope (``jsonrpc`` / ``method`` / ``id``
/ ``params``) and a response envelope (``jsonrpc`` / ``id`` / ``result`` **or**
``error``). This module is the one place that knows those shapes and the ACS
error-code table (spec §17.1). Nothing here validates against the JSON schemas —
that is ``schemas.py`` — and nothing here decides anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Any


class AcsErrorCode(IntEnum):
    """The JSON-RPC error codes ACS uses (spec §17.1) plus the standard ones.

    The ``-32000..-32099`` band is the JSON-RPC "server error" range ACS
    reserves for application errors; the ``-327xx`` codes are the standard
    JSON-RPC pre-defined errors. Anything unexpected becomes ``INTERNAL_ERROR``.
    """

    # ── ACS application errors (§17.1) ───────────────────────────────────────
    SESSION_REFUSED = -32000
    UNSUPPORTED_VERSION = -32001
    PROVENANCE_REQUIRED = -32002
    CAPABILITY_NOT_NEGOTIATED = -32003
    SIGNATURE_INVALID = -32004
    REPLAY_DETECTED = -32005
    TIMESTAMP_OUT_OF_WINDOW = -32006
    CHAIN_MISMATCH = -32007

    # ── Standard JSON-RPC 2.0 errors ─────────────────────────────────────────
    PARSE_ERROR = -32700
    INVALID_REQUEST = -32600
    METHOD_NOT_FOUND = -32601
    INVALID_PARAMS = -32602
    INTERNAL_ERROR = -32603


# Default human messages per code, so a raise site need not repeat them.
_DEFAULT_MESSAGES: dict[int, str] = {
    AcsErrorCode.SESSION_REFUSED: "Session refused",
    AcsErrorCode.UNSUPPORTED_VERSION: "Unsupported ACS version",
    AcsErrorCode.PROVENANCE_REQUIRED: "Provenance required by policy",
    AcsErrorCode.CAPABILITY_NOT_NEGOTIATED: "Capability not negotiated",
    AcsErrorCode.SIGNATURE_INVALID: "Signature invalid",
    AcsErrorCode.REPLAY_DETECTED: "Replay detected",
    AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW: "Timestamp out of window",
    AcsErrorCode.CHAIN_MISMATCH: "Chain hash mismatch",
    AcsErrorCode.PARSE_ERROR: "Parse error",
    AcsErrorCode.INVALID_REQUEST: "Invalid request",
    AcsErrorCode.METHOD_NOT_FOUND: "Method not found",
    AcsErrorCode.INVALID_PARAMS: "Invalid params",
    AcsErrorCode.INTERNAL_ERROR: "Internal error",
}


class AcsError(Exception):
    """A JSON-RPC error carrying an ACS code, a message and optional data.

    Raised anywhere in the wire layer that wants the request to terminate with
    a JSON-RPC ``error`` response rather than a decision. The server catches it
    and renders :meth:`to_wire`.
    """

    def __init__(self, code: AcsErrorCode, message: str | None = None, data: Any = None) -> None:
        """Build an error.

        Args:
            code: The ACS/JSON-RPC code.
            message: Human message; defaults to the code's standard message.
            data: Optional structured detail attached to the error.
        """
        self.code = code
        self.message = message or _DEFAULT_MESSAGES.get(code, "Error")
        self.data = data
        super().__init__(self.message)

    def to_wire(self) -> dict[str, Any]:
        """Render the JSON-RPC ``error`` object."""
        obj: dict[str, Any] = {"code": int(self.code), "message": self.message}
        if self.data is not None:
            obj["data"] = self.data
        return obj


@dataclass
class Request:
    """A parsed JSON-RPC request envelope.

    Attributes:
        method: The method name.
        id: The JSON-RPC correlation id (string or number).
        params: The ``params`` object (ACS params; may be empty).
        raw: The original envelope dict, untouched (what signatures hash over).
    """

    method: str
    id: Any
    params: dict[str, Any]
    raw: dict[str, Any]

    @classmethod
    def parse(cls, body: Any) -> "Request":
        """Parse an incoming body into a :class:`Request`.

        Args:
            body: The decoded JSON body of the POST.

        Returns:
            A :class:`Request`.

        Raises:
            AcsError: ``INVALID_REQUEST`` if the top-level shape is wrong.
        """
        if not isinstance(body, dict):
            raise AcsError(AcsErrorCode.INVALID_REQUEST, "Request must be a JSON object")
        if body.get("jsonrpc") != "2.0":
            raise AcsError(AcsErrorCode.INVALID_REQUEST, "jsonrpc must be '2.0'")
        method = body.get("method")
        if not isinstance(method, str) or not method:
            raise AcsError(AcsErrorCode.INVALID_REQUEST, "method must be a non-empty string")
        if "id" not in body:
            raise AcsError(AcsErrorCode.INVALID_REQUEST, "id is required")
        ident = body.get("id")
        if not isinstance(ident, (str, int, float)) or isinstance(ident, bool):
            raise AcsError(AcsErrorCode.INVALID_REQUEST, "id must be a string or number")
        params = body.get("params")
        params = params if isinstance(params, dict) else {}
        return cls(method=method, id=ident, params=params, raw=body)

    @property
    def payload(self) -> dict[str, Any]:
        """The hook-specific ``params.payload`` object (empty when absent)."""
        payload = self.params.get("payload")
        return payload if isinstance(payload, dict) else {}

    @property
    def metadata(self) -> dict[str, Any]:
        """The ``params.metadata`` object (empty when absent)."""
        meta = self.params.get("metadata")
        return meta if isinstance(meta, dict) else {}

    @property
    def session_id(self) -> str:
        """The session id from ``params.metadata.session_id`` (``""`` absent)."""
        value = self.metadata.get("session_id")
        return value if isinstance(value, str) else ""

    @property
    def request_id(self) -> str:
        """The ``params.request_id`` (``""`` when absent)."""
        value = self.params.get("request_id")
        return value if isinstance(value, str) else ""

    @property
    def acs_version(self) -> str:
        """The ``params.acs_version`` (``""`` when absent)."""
        value = self.params.get("acs_version")
        return value if isinstance(value, str) else ""


def success_response(ident: Any, result: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC success response envelope.

    Args:
        ident: The request id to echo.
        result: The ``result`` object (an ``AcsResult`` or a ``ServerHello``).

    Returns:
        A JSON-RPC response dict.
    """
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def error_response(ident: Any, error: AcsError) -> dict[str, Any]:
    """Build a JSON-RPC error response envelope.

    Per JSON-RPC 2.0 the ``id`` is echoed when known, else ``null``.

    Args:
        ident: The request id, or ``None`` when it could not be determined.
        error: The :class:`AcsError` to render.

    Returns:
        A JSON-RPC response dict.
    """
    return {"jsonrpc": "2.0", "id": ident, "error": error.to_wire()}
