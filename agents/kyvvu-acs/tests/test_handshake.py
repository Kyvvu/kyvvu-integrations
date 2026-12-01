# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The handshake: methods_evaluated is exactly the intersection."""

from __future__ import annotations

import pytest

from kyvvu_acs.acs import handshake
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode


def _client_hello(methods: list[str], versions: list[str] | None = None) -> dict[str, object]:
    return {
        "acs_versions_supported": versions or ["0.1.0"],
        "methods_implemented": methods,
        "transports_supported": ["http"],
        "provenance_producer": "none",
    }


def test_methods_evaluated_is_the_intersection() -> None:
    """methods_evaluated is exactly client's methods ∩ Guardian's evaluated set."""
    client = _client_hello(
        ["steps/toolCallRequest", "steps/userMessage", "steps/turnEnd", "system/ping"]
    )
    evaluated = {"steps/toolCallRequest", "steps/userMessage", "steps/agentResponse"}
    hello = handshake.build_server_hello(
        client,
        methods_evaluated=evaluated,
        on_decision_failure="deny",
        default_timeout_ms=5000,
        skew_window_ms=300000,
        allow_unsigned=True,
    )
    assert set(hello["methods_evaluated"]) == {"steps/toolCallRequest", "steps/userMessage"}
    assert hello["negotiated_version"] == "0.1.0"
    assert hello["on_decision_failure"] == "deny"
    assert hello["signature_algorithms_supported"] == []  # allow_unsigned -> nothing to offer


def test_signed_guardian_advertises_hmac() -> None:
    """When signatures are required, the Guardian advertises HMAC-SHA256."""
    hello = handshake.build_server_hello(
        _client_hello(["steps/userMessage"]),
        methods_evaluated={"steps/userMessage"},
        on_decision_failure="deny",
        default_timeout_ms=5000,
        skew_window_ms=300000,
        allow_unsigned=False,
    )
    assert hello["signature_algorithms_supported"] == ["HMAC-SHA256"]


def test_unsupported_version_rejected() -> None:
    """A client with no shared major version is UNSUPPORTED_VERSION."""
    with pytest.raises(AcsError) as exc:
        handshake.build_server_hello(
            _client_hello(["steps/userMessage"], versions=["9.0.0"]),
            methods_evaluated={"steps/userMessage"},
            on_decision_failure="deny",
            default_timeout_ms=5000,
            skew_window_ms=300000,
            allow_unsigned=True,
        )
    assert exc.value.code == AcsErrorCode.UNSUPPORTED_VERSION


def test_empty_intersection() -> None:
    """A client that evaluates nothing the Guardian covers gets an empty list."""
    hello = handshake.build_server_hello(
        _client_hello(["steps/turnEnd"]),
        methods_evaluated={"steps/toolCallRequest"},
        on_decision_failure="proceed",
        default_timeout_ms=5000,
        skew_window_ms=300000,
        allow_unsigned=True,
    )
    assert hello["methods_evaluated"] == []
