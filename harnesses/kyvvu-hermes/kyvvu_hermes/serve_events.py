"""The Hermes event endpoint, installed inside ``kyvvu-serve``.

``kyvvu-serve --extension kyvvu_hermes.serve_events:install`` adds
``POST /hermes/event`` to the engine's server. The Hermes plugin sends every
hook to it. This process alone maps events to actions, holds the task state
of each Hermes session, and asks the engine for decisions.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from kyvvu_engine import (
    Action,
    ActionKind,
    Behavior,
    EvalContext,
    PolicyResult,
    compliant_action_id,
    compliant_task_id,
    harness_decision,
)
from kyvvu_templates import limits
from kyvvu_templates.limits import MappingError

from kyvvu_hermes import config as config_mod
from kyvvu_hermes.mapper import capture_event

logger = logging.getLogger("kyvvu.hermes.serve")
EVENT_PATH = "/hermes/event"
RULE_KEY_PREFIX = "kyvvu:"
COMPLETION_FIELDS = ("status", "result", "result_chars", "error_type", "error_message", "duration_ms")


@dataclass
class Call:
    """One tool call between its evaluation and its completion."""

    behavior: Behavior
    digest: str
    state: str  # allowed | warned | ask | denied | running
    engine_recorded: bool = False


@dataclass
class Session:
    """The open task of one Hermes session."""

    task_id: str
    seq: int = 0
    hard_block: bool = False
    calls: dict[str, Call] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq


def args_digest(tool_name: Any, args: Any) -> str:
    text = json.dumps([tool_name, args], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def call_key(data: dict[str, Any]) -> str:
    """The action identity of a tool call, stable across its hooks."""
    parts = [str(data.get(name) or "") for name in ("api_request_id", "tool_call_id")]
    return compliant_action_id(".".join(part for part in parts if part)) if parts[1] else ""


def describe(behavior: Behavior) -> str:
    """A short label of a call for the sidecar log: its name and command or target."""
    properties = behavior.properties
    target = properties.get("target")
    subject = properties.get("command") or (target.get("host") if isinstance(target, dict) else "") or ""
    subject = " ".join(str(subject).split())
    return f"{behavior.step_name}: {subject[:77] + '...' if len(subject) > 80 else subject}".rstrip(": ")


class Service:
    """Maps Hermes events, evaluates them and keeps per-session task state."""

    def __init__(self, runner: Any, cfg: config_mod.Config) -> None:
        self.runner = runner
        self.cfg = cfg
        self.sessions: dict[str, Session] = {}
        self.guard = threading.Lock()
        self.agent_id = cfg.agent_id or runner.policy_status().agent_id or runner.settings.agent_key or "local-agent"

    # -- engine access -------------------------------------------------------

    def _context(self, task_id: str) -> dict[str, Any]:
        return EvalContext(
            agent_id=self.agent_id, task_id=task_id, environment=self.cfg.environment,
        ).model_dump(mode="json", exclude_none=True)

    def _evaluate(self, behavior: Behavior) -> Any:
        from kyvvu_engine.serve import EvaluateRequest, evaluate

        return evaluate(EvaluateRequest.model_validate({
            "intended": behavior.model_dump(mode="json", exclude_none=True),
            "context": self._context(behavior.task_id),
        }), runner=self.runner)

    def _record(self, behavior: Behavior) -> None:
        from kyvvu_engine.serve import RecordRequest, record

        record(RecordRequest.model_validate({
            "step": behavior.model_dump(mode="json", exclude_none=True),
            "context": self._context(behavior.task_id),
        }), runner=self.runner)

    def _capture(self, session: Session, event: dict[str, Any], **envelope: Any) -> Behavior:
        return capture_event(
            event, task_id=session.task_id, agent_id=self.agent_id,
            template_path=self.cfg.template_file or None, **envelope,
        )

    # -- sessions ------------------------------------------------------------

    def _session(self, data: dict[str, Any], *, started: bool = False) -> Session:
        """Return the session's open task, opening one on its first event."""
        session_id = str(data.get("session_id") or "no-session")
        with self.guard:
            session = self.sessions.get(session_id)
            if session is not None:
                return session
            # A session first seen without on_session_start was resumed, or this
            # sidecar restarted. Its earlier task is gone, so it gets a new one.
            suffix = "" if started else f".r{int(time.time())}"
            session = Session(task_id=compliant_task_id(f"{session_id}{suffix}"))
            start = {"event": "on_session_start", "session_id": session_id,
                     "model": data.get("model"), "platform": data.get("platform")}
            self._record(self._capture(session, start, seq=session.next_seq()))
            self.sessions[session_id] = session
            return session

    def _finalize(self, data: dict[str, Any]) -> None:
        with self.guard:
            session = self.sessions.pop(str(data.get("session_id") or "no-session"), None)
        if session is None:
            return
        with session.lock:
            closing = self._capture(session, {"event": "on_session_finalize", **data}, seq=session.next_seq())
            if session.hard_block:
                closing = closing.model_copy(update={
                    "kind": ActionKind.task_error,
                    "properties": {**closing.properties, "error": "a tool call was blocked by policy in this task"},
                })
            self._record(closing)
            from kyvvu_engine.serve import EndTaskRequest, end_task

            end_task(EndTaskRequest(task_id=session.task_id, agent_id=self.agent_id), runner=self.runner)

    # -- tool calls ----------------------------------------------------------

    def _find(self, session: Session, data: dict[str, Any]) -> tuple[str, Call | None]:
        key = call_key(data)
        if key:
            return key, session.calls.get(key)
        digest = args_digest(data.get("tool_name"), data.get("args"))
        for candidate, call in reversed(list(session.calls.items())):
            if call.digest == digest and call.state != "running":
                return candidate, call
        return "", None

    def _input_denial(self, session: Session, data: dict[str, Any], key: str, reason: str) -> dict[str, Any]:
        """Refuse a call whose input cannot be evaluated in full, and record it."""
        session.hard_block = True
        try:
            denial = self._capture(
                session, {"event": "input_denial", "tool_name": data.get("tool_name"), "call_id": key},
                action_id=key, seq=session.next_seq(),
            ).model_copy(update={"output": {"status": "blocked", "error": reason}})
            self._record(denial)
        except Exception as exc:  # noqa: BLE001 - recording must not replace the refusal
            logger.warning("could not record the input denial: %s", exc)
        logger.info("block  %s  (input could not be evaluated: %s)", data.get("tool_name"), reason)
        # Refused in monitor mode too: an action that cannot be mapped cannot be recorded as what it is.
        return {"decision": "block", "message": f"[kyvvu] input could not be evaluated: {reason}"}

    def _answer(self, decision: str, message: str = "", **extra: Any) -> dict[str, Any]:
        if decision != "allow" and not self.cfg.enforce:
            logger.warning("monitor mode, not enforced: %s", message)
            return {"decision": "allow", "message": f"[kyvvu] (monitor) {message}"}
        return {"decision": decision, "message": f"[kyvvu] {message}" if message else "", **extra}

    def _verdict(self, behavior: Behavior) -> tuple[str, str, bool]:
        """Evaluate and classify: (allow|warn|ask|deny, policy names, recorded by engine)."""
        result = self._evaluate(behavior)
        policies = [PolicyResult.model_validate(policy) for policy in result.policies]
        decision = harness_decision(Action(result.action), policies, can_show_warning=True)
        if result.blocked and decision in {"allow", "warn"}:
            decision = "deny"
        names = "; ".join(policy.name for policy in policies if policy.violated) or "policy"
        return decision, names, bool(result.blocked)

    def _evaluate_call(
        self, session: Session, data: dict[str, Any], key: str, *, can_ask: bool, why_not: str, final: bool = False,
    ) -> dict[str, Any]:
        """Map and evaluate a call, and keep it under ``key`` for its later hooks.

        ``final`` marks the evaluation of arguments that changed after the
        first one; it gets an action identity of its own.
        """
        key = key or compliant_action_id(f"call-{uuid4().hex}")
        action_id = compliant_action_id(f"{key}.final") if final else key
        if action_id in session.used:
            # Some providers repeat tool call ids; an action identity is used once per task.
            action_id = compliant_action_id(f"{action_id}.{len(session.used)}")
        session.used.add(action_id)
        try:
            limits.data_size(data.get("args"))
            behavior = self._capture(
                session, {"event": "pre_tool_call", **data, "call_id": action_id}, action_id=action_id,
            )
            limits.require_policy_payload(behavior.input, behavior.properties)
        except MappingError as exc:
            session.calls.pop(key, None)
            return self._input_denial(session, data, action_id, str(exc))
        decision, names, recorded = self._verdict(behavior)
        call = Call(behavior, args_digest(data.get("tool_name"), data.get("args")), "allowed", recorded)
        session.calls[key] = call
        label = describe(behavior)
        if decision == "allow":
            logger.info("allow  %s", label)
            return self._answer("allow")
        if decision == "warn":
            call.state = "warned"
            if can_ask and self.cfg.enforce:
                logger.info("ask    %s  (warning: %s)", label, names)
                return self._answer("approve", f"policy warning: {names}", rule_key=RULE_KEY_PREFIX + key)
            logger.warning("warn   %s  (%s)", label, names)
            return {"decision": "allow", "message": f"[kyvvu] policy warning: {names}"}
        if decision == "ask" and can_ask:
            logger.info("ask    %s  (approval required: %s)", label, names)
            call.state = "ask"
            if not self.cfg.enforce:
                call.state = "allowed"
            return self._answer("approve", f"approval required by policy: {names}", rule_key=RULE_KEY_PREFIX + key)
        call.state = "denied" if self.cfg.enforce else "allowed"
        if self.cfg.enforce:
            session.hard_block = decision == "deny" or session.hard_block
        logger.info("block  %s  (%s)", label, names)
        if decision == "ask":
            return self._answer("block", f"approval required by policy ({names}), but {why_not}")
        return self._answer("block", f"blocked by policy: {names}")

    def _pre_tool_call(self, body: dict[str, Any]) -> dict[str, Any]:
        data = body["data"]
        given = body.get("approval")
        approval: dict[str, Any] = given if isinstance(given, dict) else {}
        session = self._session(data)
        with session.lock:
            return self._evaluate_call(
                session, data, call_key(data), can_ask=bool(approval.get("available")),
                why_not=str(approval.get("reason") or "nobody can be asked"),
            )

    def _tool_execution(self, body: dict[str, Any]) -> dict[str, Any]:
        """Confirm the final arguments and settle an approval before the tool runs."""
        data = body["data"]
        session = self._session(data)
        with session.lock:
            key, call = self._find(session, data)
            if call is None or call.digest != args_digest(data.get("tool_name"), data.get("args")):
                # Not evaluated yet, or the arguments changed after evaluation.
                # No prompt can be shown at this point, so a needed approval denies.
                answer = self._evaluate_call(
                    session, data, key, can_ask=False, final=call is not None,
                    why_not="the call can no longer be put to the user",
                )
                current = session.calls.get(key) if key else None
                if answer["decision"] == "allow" and current is not None and current.state != "denied":
                    current.state = "running"
                return answer
            if call.state == "denied":
                return self._answer("block", "blocked by policy")
            if call.state == "ask":
                # Hermes ran its approval prompt and went on to execute: record the
                # pass, then evaluate again so the gate policy sees it.
                gate = self._capture(
                    session, {"event": "native_gate", "approves": call.behavior.properties.get("call_id"),
                              "decision": "pass"},
                    action_id=compliant_action_id(f"{call.behavior.action_id}.gate"), seq=session.next_seq(),
                )
                self._record(gate)
                approved = call.behavior.model_copy(update={
                    "action_id": compliant_action_id(f"{call.behavior.action_id}.approved"),
                })
                decision, names, recorded = self._verdict(approved)
                call.behavior, call.engine_recorded = approved, recorded
                if decision not in {"allow", "warn"}:
                    call.state = "denied"
                    session.hard_block = True
                    logger.info("block  %s  (after approval: %s)", describe(approved), names)
                    return self._answer("block", f"blocked by policy after approval: {names}")
            if call.state in {"ask", "warned"} and self.cfg.enforce:
                logger.info("       %s  approved by the user", describe(call.behavior))
            call.state = "running"
            return self._answer("allow")

    def _post_tool_call(self, data: dict[str, Any]) -> None:
        session = self._session(data)
        with session.lock:
            key = call_key(data)
            call = session.calls.pop(key, None) if key else None
            if call is None:
                tool = data.get("tool_name")
                running = [name for name, item in session.calls.items()
                           if item.state == "running" and item.behavior.properties.get("tool_name") == tool]
                call = session.calls.pop(running[0]) if running else None
            if call is None:
                return
            if call.state == "ask":
                # The prompt did not lead to execution: denied, timed out or unanswerable.
                self._record(self._capture(
                    session, {"event": "native_gate", "approves": call.behavior.properties.get("call_id"),
                              "decision": "deny"},
                    action_id=compliant_action_id(f"{call.behavior.action_id}.gate"), seq=session.next_seq(),
                ))
                logger.info("       %s  not approved", describe(call.behavior))
                return
            if call.state == "warned" and data.get("status") == "blocked":
                logger.info("       %s  not approved", describe(call.behavior))
            if call.state not in {"running", "allowed", "warned"} or data.get("status") == "blocked":
                return
            completed = call.behavior
            if call.engine_recorded:
                # Monitor mode: the engine recorded the refused intent; the execution gets its own identity.
                completed = completed.model_copy(update={
                    "action_id": compliant_action_id(f"{completed.action_id}.executed"),
                })
            output = {name: data[name] for name in COMPLETION_FIELDS if data.get(name) is not None}
            self._record(completed.model_copy(update={
                "output": output or {"status": "ok"}, "seq": session.next_seq(),
            }))

    def _post_api_request(self, data: dict[str, Any]) -> None:
        session = self._session(data)
        with session.lock:
            self._record(self._capture(
                session, {"event": "post_api_request", **data},
                action_id=compliant_action_id(f"llm-{uuid4().hex}"), seq=session.next_seq(),
            ))

    # -- dispatch ------------------------------------------------------------

    def handle(self, body: dict[str, Any]) -> dict[str, Any]:
        event = body.get("event")
        data = body.get("data")
        if not isinstance(data, dict):
            raise ValueError("event data must be an object")
        body = {**body, "data": data}
        if event == "pre_tool_call":
            return self._pre_tool_call(body)
        if event == "tool_execution":
            return self._tool_execution(body)
        if event == "post_tool_call":
            self._post_tool_call(data)
        elif event == "post_api_request":
            self._post_api_request(data)
        elif event == "on_session_start":
            self._session(data, started=True)
        elif event == "on_session_finalize":
            self._finalize(data)
        else:
            raise ValueError(f"unknown Hermes event {event!r}")
        return {"decision": "allow", "message": ""}


def install(app: Any) -> None:
    """Add the Hermes event endpoint to the kyvvu-serve application."""
    from fastapi import Body, HTTPException

    if not logger.handlers:
        # One line per decision in the sidecar log (serve.log, readable by its owner only).
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s [kyvvu] %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    service = Service(app.state.kyvvu_runner, config_mod.load())
    app.state.kyvvu_hermes = service

    def hermes_event(body: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        try:
            return service.handle(body)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    app.add_api_route(EVENT_PATH, hermes_event, methods=["POST"])
