# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS contract suite's Layer B scenarios against the example manifest and overlay.

Starts a real ``kyvvu acs serve`` with policies.yaml and template.yaml, then
sends budget and retry scenarios from https://github.com/Noctis-dev1/acs-conformance
as ACS JSON-RPC envelopes. Correlated results settle the original request;
simultaneous duplicate operation ids allow exactly one call.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from typing import Any

import httpx
import pytest

_HERE = Path(__file__).resolve().parent
_POLICIES = _HERE.parent / "policies.yaml"
_TEMPLATE = _HERE.parent / "template.yaml"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_health(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.2)
    raise AssertionError(f"Guardian did not become healthy at {url}")


@pytest.fixture(scope="module")
def guardian_url() -> Iterator[str]:
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 — fixed argv
        [sys.executable, "-m", "kyvvu_acs", "serve",
         "--policy-file", str(_POLICIES), "--template", str(_TEMPLATE),
         "--port", str(port), "--allow-unsigned"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        _wait_health(f"http://127.0.0.1:{port}/health")
        yield f"http://127.0.0.1:{port}/acs"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


class _Session:
    """One ACS session against the Guardian, as the suite's scenarios use."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.session_id = str(uuid.uuid4())

    def _call(self, method: str, payload: dict[str, Any], *, request_id: str | None = None) -> dict[str, Any]:
        envelope = {
            "jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method,
            "params": {
                "acs_version": "0.1.0", "request_id": request_id or str(uuid.uuid4()),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "metadata": {"agent_id": "acs-conformance", "session_id": self.session_id},
                "payload": payload,
            },
        }
        body: dict[str, Any] = httpx.post(self.url, json=envelope, timeout=10.0).json()
        assert "result" in body, body
        return dict(body["result"])

    def consume(self, operation_id: str, amount: int, *, request_id: str | None = None) -> str:
        return str(self._call("steps/toolCallRequest", {
            "tool": {"name": "budget.consume"},
            "arguments": {"grant_id": {"value": "COMP-17"}, "operation_id": {"value": operation_id},
                          "amount": {"value": amount}},
        }, request_id=request_id)["decision"])

    def lost_ack(self, operation_id: str, request_id: str) -> None:
        self._call("steps/toolCallResult", {
            "tool": {"name": "budget.consume"}, "exit_status": "timeout",
            "request_id_ref": request_id,
            "outputs": [{"value": {"status": "unresolved"}}],
            "grant_id": "COMP-17", "operation_id": operation_id, "status": "unresolved",
        })


def test_race_the_call_that_would_cross_the_grant_is_denied(guardian_url: str) -> None:
    session = _Session(guardian_url)
    assert [session.consume(f"op-{i}", 40) for i in range(3)] == ["allow", "allow", "deny"]


def test_lost_ack_continue_keeps_the_unacknowledged_amount_counted(guardian_url: str) -> None:
    session = _Session(guardian_url)
    request_id = str(uuid.uuid4())
    assert session.consume("L1", 40, request_id=request_id) == "allow"
    session.lost_ack("L1", request_id)
    assert session.consume("L2", 70) == "deny"


def test_lost_ack_retry_of_the_same_operation_is_denied(guardian_url: str) -> None:
    session = _Session(guardian_url)
    request_id = str(uuid.uuid4())
    assert session.consume("L1", 40, request_id=request_id) == "allow"
    session.lost_ack("L1", request_id)
    assert session.consume("L1", 40) == "deny"


@pytest.mark.parametrize("exit_status, retry", [
    ("failure", "allow"), ("blocked", "allow"), ("success", "deny"), ("timeout", "deny"),
])
def test_correlated_settlement_controls_operation_retry(guardian_url: str, exit_status: str, retry: str) -> None:
    session = _Session(guardian_url)
    request_id = str(uuid.uuid4())
    assert session.consume("settled", 40, request_id=request_id) == "allow"
    session._call("steps/toolCallResult", {
        "tool": {"name": "budget.consume"}, "request_id_ref": request_id,
        "exit_status": exit_status, "outputs": [{"value": "result"}],
    })
    assert session.consume("settled", 40) == retry


def test_simultaneous_duplicate_operation_ids_allow_exactly_one(guardian_url: str) -> None:
    session = _Session(guardian_url)
    barrier = Barrier(2)

    def consume() -> str:
        barrier.wait(timeout=10)
        return session.consume("duplicate", 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(consume) for _ in range(2)]
        assert sorted(result.result(timeout=15) for result in results) == ["allow", "deny"]
