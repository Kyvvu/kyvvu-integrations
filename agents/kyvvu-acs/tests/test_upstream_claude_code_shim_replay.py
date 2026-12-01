# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The upstream ACS Claude Code shim's own requests get Kyvvu's decisions.

``tests/events/shim/`` holds the exact JSON-RPC envelopes the OWASP ACS
reference shim (``reference-implementations/agt/hosts/claude-code/acs-hook.ts``
at commit 834f3f0) sends for a ``PreToolUse`` of the Bash tool: one for
``rm -rf /`` and one for ``ls -la``. They were produced by running that
commit's ``buildEnvelope`` with its ``claude-code.hookmap.yaml`` request entry
on a Claude Code ``PreToolUse`` event, not written by hand: the method, the
``id`` equal to ``request_id``, ``agent_id: claude-code``, the
``description`` argument riding beside ``command``, and ``raw_command`` are
the shim's, not ours.

Each is replayed unchanged except for its timestamp — refreshed in the shim's
own format so the Guardian's replay-freshness window accepts it — to a real
Guardian accepting unsigned envelopes (``--allow-unsigned``), once enforcing the
bundled baseline (``--baseline``) and once the example ACS Guardian manifest.
Either way the destructive command is denied and the listing allowed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests._support import assert_valid_response, guardian_on_baseline, guardian_on_manifest, post

_SHIM = Path(__file__).resolve().parent / "events" / "shim"
_RM_RF_ROOT = _SHIM / "toolCallRequest_rm_rf_root.json"
_LS_LA = _SHIM / "toolCallRequest_ls_la.json"


def _replayed(path: Path) -> dict[str, Any]:
    """The captured envelope, with only its timestamp made current (``toISOString`` shape)."""
    envelope: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    envelope["params"]["timestamp"] = now
    return envelope


def _decide(client: TestClient, path: Path) -> dict[str, Any]:
    body = post(client, _replayed(path))
    assert_valid_response(body)
    assert "result" in body, body
    result: dict[str, Any] = body["result"]
    return result


_GUARDIANS: list[Any] = [
    pytest.param(guardian_on_baseline, id="baseline"),
    pytest.param(guardian_on_manifest, id="acs-guardian-manifest"),
]


@pytest.mark.parametrize("guardian", _GUARDIANS)
def test_upstream_shim_rm_rf_root_is_denied_and_ls_la_allowed(
    guardian: Callable[..., TestClient], tmp_path: Path,
) -> None:
    """One shim session: the root delete is refused by policy, the listing runs."""
    with guardian(tmp_path / "logs", allow_unsigned=True) as client:
        removal = _decide(client, _RM_RF_ROOT)
        listing = _decide(client, _LS_LA)

    assert removal["decision"] == "deny", removal
    assert removal["reason_codes"] == ["kyvvu_block"], removal
    assert "No recursive delete of root" in {
        ref["policy_name"] for ref in removal["policy_references"]
    }, removal
    assert listing["decision"] == "allow", listing
    assert not listing.get("policy_references"), listing


@pytest.mark.parametrize("guardian", _GUARDIANS)
def test_upstream_shim_ls_la_alone_is_allowed(
    guardian: Callable[..., TestClient], tmp_path: Path,
) -> None:
    """The listing is allowed on its own merits, not because a deny came first."""
    with guardian(tmp_path / "logs", allow_unsigned=True) as client:
        listing = _decide(client, _LS_LA)
    assert listing["decision"] == "allow", listing


def test_captured_shim_envelopes_carry_the_upstream_request_shape() -> None:
    """The fixtures are the upstream shim's requests, not Kyvvu's own shim's."""
    for path, command in ((_RM_RF_ROOT, "rm -rf /"), (_LS_LA, "ls -la")):
        envelope = json.loads(path.read_text(encoding="utf-8"))
        params = envelope["params"]
        assert envelope["method"] == "steps/toolCallRequest"
        assert envelope["id"] == params["request_id"], "buildEnvelope reuses one uuid for both"
        assert params["metadata"]["agent_id"] == "claude-code", "the hookmap's host"
        payload = params["payload"]
        assert payload["tool"] == {"name": "Bash"}
        assert payload["raw_command"] == command
        assert payload["arguments"]["command"] == {"value": command}
        assert set(payload["arguments"]) == {"command", "description"}
        assert "capability" not in payload, "the upstream shim sends no capability"
