# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The FastAPI app: ``POST /acs`` (JSON-RPC) and ``GET /health``.

The server holds a :class:`~kyvvu_acs.acs.decider.Decider` and a
:class:`~kyvvu_acs.acs.config.WireConfig`, and nothing engine-related. It parses
each envelope into a :class:`~kyvvu_acs.acs.decider.Hook` once, calls the
decider, and renders the :class:`~kyvvu_acs.acs.decider.AcsDecision` into a
response. Every failure becomes a well-formed JSON-RPC response — never an HTTP
error page or a non-JSON body, because a shim reads a non-JSON body as "the hook
never fired" and proceeds.

The server owns the wire protocol: JSON-RPC framing, schema validation,
signature, replay, the ContextEntry chain, the handshake, the 19-method table
and its eligibility, the single not-eligible downgrade, the §9.2 ``ask``
substitution, the error registry and the envelope logs.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request as StarletteRequest
from fastapi.responses import JSONResponse

from kyvvu_acs.acs import handshake, schemas, signature
from kyvvu_acs.acs.chain import SessionChain
from kyvvu_acs.acs.config import WireConfig
from kyvvu_acs.acs.decider import AcsDecision, Decider, Hook
from kyvvu_acs.acs.envelope import (
    AcsError,
    AcsErrorCode,
    Request,
    error_response,
    success_response,
)
from kyvvu_acs.acs.envelope_log import EnvelopeLog
from kyvvu_acs.acs.hooks import (
    MCP_NAMESPACE,
    MCP_PREFIX,
    closed_session,
    is_content_bearing,
    is_decision_eligible,
    spec_for,
)
from kyvvu_acs.acs.replay import ReplayGuard

_ACS_VERSION = "0.1.0"

# Methods this Guardian explicitly refuses as not-negotiated capabilities.
_NOT_NEGOTIATED_PREFIXES = ("agbom/", "protocols/A2A/")


def create_app(
    decider: Decider,
    config: WireConfig,
    *,
    methods_evaluated: set[str] | None = None,
) -> FastAPI:
    """Build the ACS Guardian FastAPI app.

    Args:
        decider: The boundary the server calls for every content-bearing hook.
        config: Wire-layer runtime configuration.
        methods_evaluated: The methods this Guardian evaluates, for the
            handshake intersection. Defaults to every decision-eligible
            ``steps/*`` method the wire layer knows plus the wrapped
            ``protocols/MCP/*`` namespace.

    Returns:
        A configured :class:`fastapi.FastAPI`.
    """
    evaluated = methods_evaluated if methods_evaluated is not None else {
        m for m in schemas.supported_methods() if is_decision_eligible(m)
    } | {MCP_NAMESPACE}
    chain = SessionChain()
    replay = ReplayGuard(skew_window_ms=config.skew_window_ms)
    envelope_log = EnvelopeLog(config.log_root)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # On shutdown, give the decider a chance to flush: a session that never
        # sent its end boundary must not lose its trace when the Guardian stops.
        # Duck-typed so the wire layer stays engine-free and a decider without a
        # close() (the test stubs) is fine.
        yield
        close = getattr(decider, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001,S110 — shutdown must never raise.
                pass

    app = FastAPI(title="Kyvvu ACS Guardian", version=_ACS_VERSION, lifespan=_lifespan)

    @app.get("/health")
    def health() -> dict[str, Any]:
        """Liveness, in the shape ``kyvvu-serve`` uses."""
        return {"status": "healthy", "acs_version": _ACS_VERSION}

    @app.post("/acs")
    async def acs(http_request: StarletteRequest) -> JSONResponse:
        """Handle one JSON-RPC call. Always returns a JSON-RPC envelope."""
        ident: Any = None
        request: Request | None = None
        try:
            body = await _read_json(http_request)
            request = Request.parse(body)
            ident = request.id
            response = _dispatch(
                request,
                decider=decider,
                config=config,
                chain=chain,
                replay=replay,
                evaluated=evaluated,
                envelope_log=envelope_log,
            )
        except AcsError as err:
            response = _signed_error(error_response(ident, err), request, config)
        except Exception:  # noqa: BLE001 — the final backstop: never leak non-JSON.
            response = _signed_error(
                error_response(ident, AcsError(AcsErrorCode.INTERNAL_ERROR, "internal error")), request, config,
            )

        try:
            envelope_log.record_envelope(request.raw if request is not None else {}, response)
        except OSError:
            # Logging must never turn a decision (or an error) into a failure.
            pass
        return JSONResponse(response)

    return app


def _signed_error(response: dict[str, Any], request: Request | None, config: WireConfig) -> dict[str, Any]:
    """Sign an error response when the request names a key this Guardian holds (§10).

    Baseline integrity covers errors: only ``system/ping`` is exempt. The error
    is signed with the Guardian's own secret for the ``key_id`` the request
    names, whether or not the request's signature verified, so a client that
    holds the same secret can tell a Guardian's refusal from a forged one. It
    stays unsigned when the request could not be parsed, carries no signature,
    names a ``key_id`` this Guardian does not hold, or is a ping.
    """
    if request is None or request.method == "system/ping":
        return response
    claimed = request.params.get("signature")
    key_id = claimed.get("key_id") if isinstance(claimed, dict) else None
    if not isinstance(key_id, str) or key_id not in config.hmac_secrets:
        return response
    return signature.sign(response, key_id, config.hmac_secrets, request.session_id)


async def _read_json(http_request: StarletteRequest) -> Any:
    """Read and decode the request body, mapping a decode failure to PARSE_ERROR."""
    raw = await http_request.body()
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AcsError(AcsErrorCode.PARSE_ERROR, "request body is not valid JSON") from exc


def _dispatch(
    request: Request,
    *,
    decider: Decider,
    config: WireConfig,
    chain: SessionChain,
    replay: ReplayGuard,
    evaluated: set[str],
    envelope_log: EnvelopeLog,
) -> dict[str, Any]:
    """Route one parsed request to its handler by method."""
    method = request.method

    if method == "system/ping":
        schema_error = schemas.validate(method, request.raw)
        if schema_error is not None:
            raise AcsError(AcsErrorCode.INVALID_PARAMS, schema_error.message)
        return success_response(request.id, _ping_result(request))

    if method == "handshake/hello":
        # Only system/ping is exempt from signing (§13): the ClientHello goes
        # through the same three checks as a hook.
        _verify_and_validate(request, config)
        return _handle_handshake(request, config=config, evaluated=evaluated)

    if method.startswith(_NOT_NEGOTIATED_PREFIXES):
        raise AcsError(AcsErrorCode.CAPABILITY_NOT_NEGOTIATED, f"{method} is not negotiated by this Guardian")

    # §17.1: a steps/* method with no HOOK_TABLE row does not exist and is
    # refused like any other unknown method, never decided. The wrapped-MCP
    # namespace has no rows by design and still reaches the decider.
    if method.startswith("steps/") and spec_for(method) is None:
        raise AcsError(AcsErrorCode.METHOD_NOT_FOUND, f"unknown method {method!r}")

    if method.startswith("steps/") or method.startswith(MCP_PREFIX):
        return _handle_hook(
            request,
            decider=decider,
            config=config,
            chain=chain,
            replay=replay,
            envelope_log=envelope_log,
        )

    raise AcsError(AcsErrorCode.METHOD_NOT_FOUND, f"unknown method {method!r}")


def _verify_and_validate(request: Request, config: WireConfig) -> str | None:
    """Check a request in the order ACS-Core expects and return the verified ``key_id``.

    1. The envelope's own shape (ids, timestamp, metadata). A malformed one is
       ``INVALID_REQUEST``.
    2. The signature, unless the Guardian accepts unsigned. A request changed
       after signing is ``SIGNATURE_INVALID`` whatever the change did to its
       payload.
    3. The payload for the method. An invalid one is ``INVALID_REQUEST`` and is
       never decided.

    Returns:
        The ``key_id`` the request verified under, or ``None`` for an accepted
        unsigned request.

    Raises:
        AcsError: ``INVALID_REQUEST`` or ``SIGNATURE_INVALID``.
    """
    shape_error = schemas.validate_envelope(request.raw)
    if shape_error is not None:
        raise AcsError(AcsErrorCode.INVALID_REQUEST, shape_error.message)
    verified_key_id = signature.verify(
        request.raw, config.hmac_secrets, allow_unsigned=config.allow_unsigned,
    )
    payload_error = schemas.validate_payload(request.method, request.raw)
    if payload_error is not None:
        raise AcsError(AcsErrorCode.INVALID_REQUEST, payload_error.message)
    return verified_key_id


def _ping_result(request: Request) -> dict[str, Any]:
    """Build the ``system/ping`` result (always an allow)."""
    echo = request.payload.get("echo", "")
    return {
        "type": "final",
        "acs_version": _ACS_VERSION,
        "request_id": request.request_id,
        "decision": "allow",
        "payload": {"status": "ok", "echo": echo, "server_timestamp": _now_iso()},
    }


def _now_iso() -> str:
    """The current UTC time as an RFC 3339 timestamp with millisecond precision."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _handle_handshake(request: Request, *, config: WireConfig, evaluated: set[str]) -> dict[str, Any]:
    """Negotiate capabilities; the ServerHello carries no decision."""
    hello = handshake.build_server_hello(
        request.payload,
        methods_evaluated=evaluated,
        on_decision_failure=config.on_decision_failure,
        default_timeout_ms=config.default_timeout_ms,
        skew_window_ms=config.skew_window_ms,
        allow_unsigned=config.allow_unsigned,
        approver_capable=config.approver_capable,
    )
    return success_response(request.id, hello)


def _build_hook(request: Request) -> Hook:
    """Parse a validated request into the boundary :class:`Hook`."""
    return Hook(
        method=request.method,
        session_id=request.session_id,
        agent_id=_str(request.metadata.get("agent_id")),
        request_id=request.request_id,
        timestamp=_str(request.params.get("timestamp")),
        payload=request.payload,
    )


def _handle_hook(
    request: Request,
    *,
    decider: Decider,
    config: WireConfig,
    chain: SessionChain,
    replay: ReplayGuard,
    envelope_log: EnvelopeLog,
) -> dict[str, Any]:
    """The hook pipeline: validate and verify, replay, decide, render, sign, chain."""
    method = request.method

    # 1-2. Check the envelope's shape, verify the signature, then check the
    #      payload. The key the request verified under is the only one a
    #      decision is signed with.
    verified_key_id = _verify_and_validate(request, config)

    # 3. Replay + freshness.
    nonce = request.params.get("nonce")
    replay.check_and_record(
        request.session_id,
        request.request_id,
        nonce if isinstance(nonce, str) else None,
        request.params.get("timestamp", "") if isinstance(request.params.get("timestamp"), str) else "",
    )

    # 4. Cross-check a client-submitted chain head before we append.
    chain.verify_client_head(request.session_id, _client_chain_head(request))

    # 5. Decide. The decider sees only a Hook; the wire layer owns every rule
    #    about which hooks may deny.
    decision = _decide(decider, _build_hook(request), config)

    # 6. A hook that is not decision-eligible may never deny.
    decision = _within_eligibility(method, decision)

    # 7. §9.2: a client that cannot ask gets a deny instead, recorded.
    if decision.decision == "ask" and not config.approver_capable:
        decision = _substitute_ask(decision, envelope_log, request)

    response = _render(request, decision, chain=chain, write_chain=is_content_bearing(method),
                       envelope_log=envelope_log, signer=verified_key_id, secrets=config.hmac_secrets)

    # 8. A closed session leaves no replay or chain state behind, so the
    #    Guardian holds state only for the sessions still open.
    closed = closed_session(method, request.session_id, request.payload)
    if closed is not None:
        replay.forget(closed)
        chain.forget(closed)
    return response


def _decide(decider: Decider, hook: Hook, config: WireConfig) -> AcsDecision:
    """Ask the decider, turning an unexpected failure into the posture's answer.

    A protocol refusal the decider raises (an :class:`AcsError`) stays a
    JSON-RPC error. Any other failure under the fail-closed posture is a
    ``deny`` that then flows through the rest of the pipeline like any
    decision: downgraded on a hook that may not deny, signed, and chained.
    Under ``proceed`` it propagates and becomes ``-32603``, which the client
    answers with its own posture.
    """
    try:
        return decider.decide(hook)
    except AcsError:
        raise
    except Exception:
        if config.on_decision_failure != "deny":
            raise
        return AcsDecision(
            decision="deny",
            reasoning="the Guardian failed to reach a decision",
            reason_codes=["guardian_error"],
        )


def _may_deny(method: str) -> bool:
    """Whether a hook may answer ``deny``/``ask`` (vs. record-and-allow).

    A wrapped ``protocols/MCP/*`` method has no step spec and is treated as
    decision-eligible; a known ``steps/*`` method follows its hook-table row.
    """
    spec = spec_for(method)
    return spec is None or is_decision_eligible(method)


def _within_eligibility(method: str, decision: AcsDecision) -> AcsDecision:
    """The single not-eligible downgrade: a hook that may not deny gets allow.

    A deny/ask on such a hook becomes a recorded allow carrying
    ``kyvvu_block_not_applicable``; any other decision is returned unchanged.
    """
    if _may_deny(method) or decision.decision == "allow":
        return decision
    codes = list(decision.reason_codes)
    if "kyvvu_block_not_applicable" not in codes:
        codes.append("kyvvu_block_not_applicable")
    return AcsDecision(
        decision="allow",
        reasoning=decision.reasoning,
        reason_codes=codes,
        policy_references=decision.policy_references,
        metadata=decision.metadata,
    )


def _substitute_ask(decision: AcsDecision, envelope_log: EnvelopeLog, request: Request) -> AcsDecision:
    """Substitute ``deny`` for an ``ask`` when the client cannot approve (§9.2).

    The missing capability is named in the reasoning, and the substitution is
    recorded in the envelope log, which §9.2 requires.
    """
    missing = "no approver is configured for this Guardian (start it with --ask)"
    reasoning = f"Approval required but {missing}. {decision.reasoning or ''}".strip()
    substituted = AcsDecision(
        decision="deny",
        reasoning=reasoning,
        reason_codes=["approver_unavailable"],
        policy_references=decision.policy_references,
        metadata=decision.metadata,
    )
    try:
        envelope_log.record_substitution(request.session_id, request.request_id, "ask", "deny", missing)
    except OSError:
        pass
    return substituted


def _render(
    request: Request,
    decision: AcsDecision,
    *,
    chain: SessionChain,
    write_chain: bool,
    envelope_log: EnvelopeLog,
    signer: str | None,
    secrets: dict[str, bytes],
) -> dict[str, Any]:
    """Render an :class:`AcsDecision` into a response envelope.

    The response is signed with *signer*, the ``key_id`` the request verified
    under, and left unsigned when it is ``None``.
    """
    result: dict[str, Any] = {
        "type": "final",
        "acs_version": _ACS_VERSION,
        "request_id": request.request_id,
        "decision": decision.decision,
    }
    # reasoning is REQUIRED on deny and ask; fill a default on a bare deny.
    if decision.reasoning:
        result["reasoning"] = decision.reasoning
    elif decision.decision in ("deny", "ask"):
        result["reasoning"] = "denied by policy"
    if decision.reason_codes:
        result["reason_codes"] = list(decision.reason_codes)
    if decision.policy_references:
        result["policy_references"] = decision.policy_references
    if decision.ask_details is not None:
        result["ask_details"] = decision.ask_details.to_wire()
    result["metadata"] = decision.metadata.to_wire()

    if write_chain:
        entry = chain.append(
            request.session_id,
            request.request_id,
            request.method,
            request.params,
            request.params.get("timestamp") if isinstance(request.params.get("timestamp"), str) else None,
        )
        result["chain_hash"] = entry.entry_hash
        try:
            envelope_log.record_context_entry(request.session_id, entry)
        except OSError:
            pass

    response = success_response(request.id, result)

    if signer is not None:
        signature.sign(response, signer, secrets, request.session_id)
    return response


def _client_chain_head(request: Request) -> str | None:
    """The client's claimed chain head from ``metadata.session_state.chain_hash``."""
    state = request.metadata.get("session_state")
    if isinstance(state, dict):
        head = state.get("chain_hash")
        return head if isinstance(head, str) else None
    return None


def _str(value: Any) -> str:
    """*value* if it is a string, else ``""``."""
    return value if isinstance(value, str) else ""
