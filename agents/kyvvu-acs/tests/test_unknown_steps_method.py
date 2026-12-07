# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""§17.1: a steps/* method that does not exist is refused with -32601.

Only the methods in HOOK_TABLE are steps; any other steps/* method is unknown
and must never reach the decider. Every known steps/* method still does, and
the wrapped-MCP namespace keeps reaching the decider without a table row.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.acs.hooks import STEP_METHODS
from kyvvu_acs.acs.server import create_app

from tests.conftest import VALID_PAYLOADS, StubDecider, make_request, wire_config


@pytest.fixture
def client(tmp_path: Path, stub: StubDecider) -> TestClient:
    return TestClient(create_app(stub, wire_config(allow_unsigned=True, log_root=tmp_path)))


@pytest.mark.parametrize("method", ["steps/doesNotExist", "steps/", "steps/toolcallrequest"])
def test_unknown_steps_method_is_refused(client: TestClient, stub: StubDecider, method: str) -> None:
    """An unknown steps/* method is answered -32601 and never decided."""
    body = client.post("/acs", json=make_request(method, {})).json()
    assert "result" not in body
    assert body["error"]["code"] == -32601
    assert stub.calls == []


def test_every_known_steps_method_reaches_the_decider(client: TestClient, stub: StubDecider) -> None:
    """All 19 steps/* methods in HOOK_TABLE still reach the decider."""
    assert len(STEP_METHODS) == 19
    for method in sorted(STEP_METHODS):
        body = client.post("/acs", json=make_request(method, VALID_PAYLOADS[method])).json()
        assert "error" not in body, (method, body)
    assert sorted(hook.method for hook in stub.calls) == sorted(STEP_METHODS)


def test_wrapped_mcp_method_still_reaches_the_decider(client: TestClient, stub: StubDecider) -> None:
    """protocols/MCP/* has no table row and keeps its current behaviour."""
    payload = {"method": "tools/call", "tool": {"name": "create_page"}, "server": "notion"}
    body = client.post("/acs", json=make_request("protocols/MCP/tools/call", payload)).json()
    assert "error" not in body, body
    assert [hook.method for hook in stub.calls] == ["protocols/MCP/tools/call"]
