# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Shared builders for the real-stack guardian and end-to-end tests.

Everything here drives a REAL Guardian — a real :class:`KyvvuGuardian` on a real
``KyvvuRunner``, built via :func:`kyvvu_acs.cli.build_guardian` — in-process
through a Starlette ``TestClient``.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from kyvvu_engine import KyvvuRunner, load_manifest_policies

from kyvvu_acs.acs import schemas
from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.server import create_app
from kyvvu_acs.cli import _build_template_overlay, build_guardian, guardian_methods_evaluated
from kyvvu_acs.guardian import KyvvuGuardian
from kyvvu_acs.settings import Settings

# The example ACS Guardian manifest, resolved from this file's location.
_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
ACS_GUARDIAN_MANIFEST = _PACKAGE_ROOT / "kyvvu_acs" / "manifests" / "acs-guardian.yaml"


def now_iso() -> str:
    """A fresh ISO-8601 UTC timestamp, inside any reasonable skew window."""
    return datetime.now(timezone.utc).isoformat()


def guardian_on_manifest(
    log_root: Path,
    *,
    allow_unsigned: bool = True,
    hmac_secrets: dict[str, bytes] | None = None,
    agent_id: str = "",
    approver_capable: bool = False,
) -> TestClient:
    """A real-stack Guardian enforcing the example ``acs-guardian.yaml``."""
    settings = Settings(
        policy_file=str(ACS_GUARDIAN_MANIFEST),
        allow_unsigned=allow_unsigned,
        hmac_secrets=hmac_secrets or {},
        log_root=log_root,
        approver_capable=approver_capable,
    )
    return TestClient(build_guardian(settings, agent_id=agent_id))


def guardian_on_baseline(log_root: Path, *, allow_unsigned: bool = True) -> TestClient:
    """A real-stack Guardian enforcing the packaged example manifest."""
    settings = Settings(allow_unsigned=allow_unsigned, log_root=log_root)
    return TestClient(build_guardian(settings))


def make_request(
    method: str,
    payload: dict[str, Any],
    *,
    session_id: str,
    request_id: str | None = None,
    timestamp: str | None = None,
    nonce: str | None = None,
    agent_id: str = "agent-1",
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a well-formed ACS request envelope for a hook."""
    params: dict[str, Any] = {
        "acs_version": "0.1.0",
        "request_id": request_id or str(uuid.uuid4()),
        "timestamp": timestamp or now_iso(),
        "metadata": {"agent_id": agent_id, "session_id": session_id},
        "payload": payload,
    }
    if nonce is not None:
        params["nonce"] = nonce
    if extra_params:
        params.update(extra_params)
    return {"jsonrpc": "2.0", "method": method, "id": str(uuid.uuid4()), "params": params}


def post(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    """POST one envelope to ``/acs`` and return the decoded JSON-RPC response."""
    response = client.post("/acs", json=envelope)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


class GuardianHooks:
    """Post hooks to one real Guardian and retain its session across a trace.

    Enter ``client`` as a context manager to close the Guardian after a test.
    Each request gets a fresh id and timestamp, with unsigned mode explicit.

    With ``trace_path`` the Guardian's runner writes its recorded trace there as
    JSONL — the same Guardian and wire app ``build_guardian`` assembles, with a
    file sink in place of the local source's ``none`` — and :meth:`trace` ends
    the session and returns what was recorded.
    """

    def __init__(
        self,
        policy_file: Path,
        log_root: Path,
        *,
        approver_capable: bool = False,
        template_path: Path | None = None,
        trace_path: Path | None = None,
    ) -> None:
        self.session_id = str(uuid.uuid4())
        self.trace_path = trace_path
        settings = Settings(
            policy_file=str(policy_file),
            allow_unsigned=True,
            log_root=log_root,
            approver_capable=approver_capable,
            template_path=template_path,
        )
        app = build_guardian(settings) if trace_path is None else _traced_app(settings, trace_path)
        self.client = TestClient(app)

    def post(
        self, method: str, payload: dict[str, Any], *, request_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a validated ACS decision; protocol errors fail independently."""
        body = post(self.client, make_request(
            method, payload, session_id=self.session_id, request_id=request_id,
        ))
        assert_valid_response(body)
        assert "result" in body, body
        result: dict[str, Any] = body["result"]
        assert result["decision"] in {"allow", "deny", "ask"}, result
        return result

    def trace(self) -> list[dict[str, Any]]:
        """End the session and return every step the runner recorded."""
        assert self.trace_path is not None, "construct with trace_path to read a trace"
        self.post("steps/sessionEnd", {"reason": "completed"})
        lines = self.trace_path.read_text().splitlines()
        return [json.loads(line) for line in lines if line.strip()]


def _traced_app(settings: Settings, trace_path: Path) -> FastAPI:
    """``build_guardian`` for a local manifest, recording the trace to *trace_path*.

    A ``template_path`` is applied as ``kyvvu acs serve --template`` applies it,
    through the CLI's own overlay builder.
    """
    template = (
        _build_template_overlay(settings.template_path)
        if settings.template_path is not None
        else None
    )
    runner = KyvvuRunner(
        policies=load_manifest_policies(settings.policy_file),
        log_location=str(trace_path), log_format="jsonl",
        api_url="", api_key="", agent_key="",
    )
    guardian = KyvvuGuardian(
        runner,
        environment=settings.environment,
        template=template,
        approver_timeout_seconds=settings.approver_timeout_seconds,
        approver_capable=settings.approver_capable,
    )
    return create_app(guardian, settings.to_wire_config(), methods_evaluated=guardian_methods_evaluated())


def platform_guardian(
    trace_path: Path, log_root: Path, *, registered_agent_id: str,
) -> TestClient:
    """A platform-mode Guardian: pinned to *registered_agent_id*, tracing to *trace_path*.

    ``build_guardian`` with an API key self-registers the Guardian's agent and
    pins the :class:`KyvvuGuardian` to the id the platform returns. This builds
    the same Guardian and wire app with that pin, on the example manifest and a
    JSONL file sink in place of the platform, so no network is involved.
    """
    settings = Settings(
        policy_file=str(ACS_GUARDIAN_MANIFEST), allow_unsigned=True, log_root=log_root,
    )
    runner = KyvvuRunner(
        policies=load_manifest_policies(settings.policy_file),
        log_location=str(trace_path), log_format="jsonl",
        api_url="", api_key="", agent_key="",
    )
    guardian = KyvvuGuardian(
        runner,
        agent_id=registered_agent_id,
        pin_agent=True,
        environment=settings.environment,
    )
    return TestClient(
        create_app(guardian, settings.to_wire_config(), methods_evaluated=guardian_methods_evaluated())
    )


def read_trace(trace_path: Path) -> list[dict[str, Any]]:
    """Every step a JSONL trace sink holds, in order."""
    lines = trace_path.read_text().splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def tool_call_request(command: str, *, tool: str = "Bash") -> dict[str, Any]:
    """A ``toolCallRequest`` payload for a shell command."""
    return {
        "tool": {"name": tool},
        "arguments": {"command": {"value": command}},
        "raw_command": command,
        "capability": "process.execute",
    }


def tool_call_result(command: str, *, request_id_ref: str, output: str = "ok") -> dict[str, Any]:
    """A ``toolCallResult`` payload settling a prior request."""
    return {
        "tool": {"name": "Bash"},
        "exit_status": "success",
        "outputs": [{"value": output}],
        "request_id_ref": request_id_ref,
        "duration_ms": 12,
    }


def user_message(text: str) -> dict[str, Any]:
    """A ``userMessage`` payload."""
    return {"content": [{"type": "text", "value": text}]}


def agent_response(text: str) -> dict[str, Any]:
    """An ``agentResponse`` payload."""
    return {"content": [{"type": "text", "value": text}]}


_RESPONSE_VALIDATOR: Draft202012Validator | None = None


def _response_validator() -> Draft202012Validator:
    """A cached validator for ``response-envelope.json`` over the vendored registry."""
    global _RESPONSE_VALIDATOR
    if _RESPONSE_VALIDATOR is None:
        schema = schemas._load_schema("response-envelope.json")
        _RESPONSE_VALIDATOR = Draft202012Validator(schema, registry=schemas._registry())
    return _RESPONSE_VALIDATOR


def assert_valid_response(body: dict[str, Any]) -> None:
    """Assert a JSON-RPC response validates against ``response-envelope.json``."""
    validator = _response_validator()
    errors = sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path))
    assert not errors, "response-envelope validation failed: " + "; ".join(
        f"{'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}" for e in errors
    )


def recompute_chain_head(
    *,
    session_id: str,
    index: int,
    request_params: dict[str, Any],
    method: str,
    previous_head: str | None,
) -> str:
    """Recompute a ContextEntry ``entry_hash`` independently of the Guardian (spec 8.2)."""
    request_hash = hashlib.sha256(canonicalize(request_params)).hexdigest()
    content: dict[str, Any] = {
        "entry_id": f"{session_id}:{index}",
        "step_id": request_params["request_id"],
        "step_type": method,
    }
    content["request_hash"] = request_hash
    timestamp = request_params.get("timestamp")
    if isinstance(timestamp, str):
        content["timestamp"] = timestamp
    prev_bytes = bytes.fromhex(previous_head) if previous_head else b""
    return hashlib.sha256(canonicalize(content) + prev_bytes).hexdigest()
