# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Capability negotiation: ClientHello -> ServerHello (handshake/hello).

The Guardian answers a client's hello with the subset of methods it will
actually evaluate (``methods_evaluated``), the negotiated spec version, and its
timeout/failure posture. ``methods_evaluated`` is the INTERSECTION of the
client's ``methods_implemented`` and the set of methods this Guardian evaluates
— passed in by the server (the Kyvvu half computes it from the template; the
wire layer never imports mapping, so it takes the set as a parameter).
"""

from __future__ import annotations

from typing import Any

from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode

# The spec version this Guardian speaks.
NEGOTIATED_VERSION = "0.1.0"


def build_server_hello(
    client_hello: dict[str, Any],
    *,
    methods_evaluated: set[str],
    on_decision_failure: str,
    default_timeout_ms: int,
    skew_window_ms: int,
    allow_unsigned: bool,
    approver_capable: bool = False,
) -> dict[str, Any]:
    """Build a ServerHello from a ClientHello and Guardian settings.

    Args:
        client_hello: The ``params.payload`` of the ``handshake/hello`` request.
        methods_evaluated: The set of methods this Guardian evaluates (the
            server passes the template-evaluated set; intersected here with the
            client's declared methods). An entry ending in ``/*`` names every
            method under that prefix (``protocols/MCP/*``).
        on_decision_failure: ``"deny"`` (fail closed) or ``"proceed"``.
        default_timeout_ms: Default per-method timeout.
        skew_window_ms: Tolerated clock skew in ms.
        allow_unsigned: Whether the Guardian accepts unsigned requests (governs
            whether it advertises HMAC-SHA256 as supported).
        approver_capable: Whether this deployment can resolve an ``ask`` (the
            ``--ask`` flag); when set, the ServerHello advertises a human
            approver.

    Returns:
        A ServerHello dict (the ``result`` of the response envelope).

    Raises:
        AcsError: ``UNSUPPORTED_VERSION`` if no advertised version shares this
            Guardian's major version.
    """
    supported = client_hello.get("acs_versions_supported", [])
    supported = supported if isinstance(supported, list) else []
    negotiated = _negotiate_version(supported)
    if negotiated is None:
        raise AcsError(
            AcsErrorCode.UNSUPPORTED_VERSION,
            f"no common ACS version; client offered {supported!r}, Guardian speaks {NEGOTIATED_VERSION}",
        )

    implemented = client_hello.get("methods_implemented", [])
    implemented = implemented if isinstance(implemented, list) else []
    evaluated = sorted({m for m in implemented if _is_evaluated(m, methods_evaluated)})

    transports = client_hello.get("transports_supported", [])
    transports = transports if isinstance(transports, list) else []
    selected_transport = _select_transport(transports)

    hello: dict[str, Any] = {
        "negotiated_version": negotiated,
        "methods_evaluated": evaluated,
        "selected_transport": selected_transport,
        "timeout_config": {"default_ms": default_timeout_ms},
        "skew_window_ms": skew_window_ms,
        "on_decision_failure": on_decision_failure,
        # HMAC-SHA256 is the only algorithm this Guardian verifies. When it only
        # accepts unsigned traffic there is nothing to advertise.
        "signature_algorithms_supported": [] if allow_unsigned else ["HMAC-SHA256"],
    }
    # An ask-capable Guardian advertises a human approver; otherwise it resolves
    # no ask (the server substitutes deny, §9.2) and advertises none.
    if approver_capable:
        hello["approver_types_supported"] = ["human"]
    return hello


def _is_evaluated(method: str, methods_evaluated: set[str]) -> bool:
    """Whether *method* is evaluated: listed exactly, or under a ``/*`` entry."""
    return method in methods_evaluated or any(
        entry.endswith("/*") and method.startswith(entry[:-1]) for entry in methods_evaluated
    )


def _negotiate_version(client_versions: list[Any]) -> str | None:
    """Pick a version sharing this Guardian's major, preferring the exact match."""
    guardian_major = NEGOTIATED_VERSION.split(".")[0]
    candidates = [v for v in client_versions if isinstance(v, str)]
    if NEGOTIATED_VERSION in candidates:
        return NEGOTIATED_VERSION
    for version in candidates:
        if version.split(".")[0] == guardian_major:
            # Answer with our own patch level within the shared major.
            return NEGOTIATED_VERSION
    return None


def _select_transport(client_transports: list[Any]) -> str:
    """Select a transport: prefer https, then http, then whatever the client has."""
    for preferred in ("https", "http", "stdio"):
        if preferred in client_transports:
            return preferred
    return "http"
