"""The Hermes event endpoint, installed inside ``kyvvu-serve``.

``kyvvu-serve --extension kyvvu_hermes.serve_events:install`` adds
``POST /hermes/event`` to the engine's server. The Hermes plugin sends every
hook to it. This process alone maps events to actions, holds the task state
of each Hermes session, and asks the engine for decisions.

A call is decided once, at ``pre_tool_call``, which Hermes fires exactly once
per execution and treats as a refusal when it fails. ``tool_execution`` only
compares: Hermes runs it around ``pre_tool_call`` in the agent loop, where no
decision exists yet, and after it in the tool dispatcher.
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
HUMAN_YES = frozenset({"once", "session", "always"})
FOR_THE_SESSION = frozenset({"session", "always"})
# Hermes answers these itself. Its dispatcher reports their end without a pre_tool_call.
CATALOG_TOOLS = frozenset({"tool_search", "tool_describe", "tool_call"})
NOT_RUN = frozenset({"blocked", "cancelled"})
COMPLETION_FIELDS = ("status", "result", "result_chars", "error_type", "error_message", "duration_ms")


@dataclass
class Call:
    """One tool call between its evaluation and its completion."""

    behavior: Behavior
    digest: str
    state: str  # allowed | warned | ask | denied | refused (at tool_execution)
    engine_recorded: bool = False
    confirmed: bool = False  # tool_execution saw the arguments the tool runs with
    policies: frozenset[str] = frozenset()  # the violated ones


@dataclass
class Session:
    """The open task of one Hermes session and the subagents working in it."""

    task_id: str
    seq: int = 0
    hard_block: bool = False
    accepted: set[str] = field(default_factory=set)  # policies whose warning the user accepted for the session
    calls: dict[str, Call] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    children: set[str] = field(default_factory=set)
    closing: dict[str, Any] | None = None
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


def policy_names(policies: frozenset[str]) -> str:
    return "; ".join(sorted(policies)) or "policy"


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
        self.parents: dict[str, str] = {}  # subagent or compacted session id -> session id that holds the task
        self.subagents: set[str] = set()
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

    def _root(self, session_id: Any) -> str:
        """The session that holds the task: a subagent works in its parent's."""
        name = str(session_id or "no-session")
        return self.parents.get(name, name)

    def _session(self, data: dict[str, Any], *, started: bool = False) -> Session:
        """Return the session's open task, opening one on its first event."""
        session_id = self._root(data.get("session_id"))
        with self.guard:
            session = self.sessions.get(session_id)
            if session is not None and self.runner.is_task_open(session.task_id):
                return session
            if session is not None:
                logger.warning("session %s was idle too long: its history is gone, a new task starts", session_id)
            # A session first seen without on_session_start was resumed, or this
            # sidecar restarted. Its earlier task is gone, so it gets a new one.
            suffix = "" if started and session is None else f".r{time.time_ns() // 1_000_000}"
            session = Session(task_id=compliant_task_id(f"{session_id}{suffix}"))
            start = {"event": "on_session_start", "session_id": session_id,
                     "model": data.get("model"), "platform": data.get("platform")}
            self._record(self._capture(session, start, seq=session.next_seq()))
            self.sessions[session_id] = session
            return session

    def _finalize(self, data: dict[str, Any]) -> None:
        name = str(data.get("session_id") or "no-session")
        root = self._root(name)
        with self.guard:
            session = self.sessions.get(root)
            if session is None or name in self.subagents:
                return  # a subagent's end is reported by subagent_stop
            if session.children:
                session.closing = data  # subagents still work in this task
                return
            self._forget(root)
        self._close(session, data)

    def _forget(self, root: str) -> None:
        del self.sessions[root]
        self.parents = {name: parent for name, parent in self.parents.items() if parent != root}
        self.subagents &= self.parents.keys()

    def _close(self, session: Session, data: dict[str, Any]) -> None:
        if not self.runner.is_task_open(session.task_id):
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

    def _subagent_start(self, data: dict[str, Any]) -> None:
        """Let a subagent work in its parent's task, so that it inherits the history."""
        child, parent = data.get("child_session_id"), data.get("parent_session_id")
        if not child or not parent or child == parent:
            return
        session = self._session({"session_id": parent})
        with self.guard:
            self.parents[str(child)] = self._root(parent)
            self.subagents.add(str(child))
            session.children.add(str(child))

    def _subagent_stop(self, data: dict[str, Any]) -> None:
        child = str(data.get("child_session_id") or "")
        root = self._root(child)
        with self.guard:
            session = self.sessions.get(root)
            if session is None:
                return
            session.children.discard(child)
            closing = session.closing
            if closing is None or session.children:
                return
            self._forget(root)
        self._close(session, closing)

    def _compacted(self, data: dict[str, Any]) -> None:
        """Keep the task when compaction moves a conversation to a new session id."""
        old, new = data.get("old_session_id"), data.get("session_id")
        if old and new and old != new:
            with self.guard:
                root = self._root(old)
                self.parents[str(new)] = root
                if str(old) in self.subagents:
                    self.subagents.add(str(new))
                session = self.sessions.get(root)
                if session is not None and str(old) in session.children:
                    session.children ^= {str(old), str(new)}  # subagent_stop will name the new id

    # -- tool calls ----------------------------------------------------------

    def _key(self, data: dict[str, Any]) -> str:
        """The call's identity in its task; a subagent's calls are kept apart from its parent's."""
        key, name = call_key(data), str(data.get("session_id") or "no-session")
        if key and name in self.subagents:
            key = compliant_action_id(f"{hashlib.sha256(name.encode()).hexdigest()[:8]}.{key}")
        return key

    def _find(self, session: Session, data: dict[str, Any]) -> tuple[str, Call | None]:
        key = self._key(data)
        if key:
            return key, session.calls.get(key)
        digest = args_digest(data.get("tool_name"), data.get("args"))
        for candidate, call in reversed(list(session.calls.items())):
            if call.digest == digest:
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

    def _verdict(self, behavior: Behavior) -> tuple[str, frozenset[str], bool]:
        """Evaluate and classify: (allow|warn|ask|deny, violated policies, recorded by engine)."""
        result = self._evaluate(behavior)
        policies = [PolicyResult.model_validate(policy) for policy in result.policies]
        decision = harness_decision(Action(result.action), policies, can_show_warning=True)
        if result.blocked and decision in {"allow", "warn"}:
            decision = "deny"
        return decision, frozenset(policy.name for policy in policies if policy.violated), bool(result.blocked)

    def _call_event(self, data: dict[str, Any], action_id: str) -> dict[str, Any]:
        name = str(data.get("session_id") or "")
        subagent = {"subagent": name} if name in self.subagents else {}
        fields = {name: value for name, value in data.items() if name not in COMPLETION_FIELDS}
        return {"event": "pre_tool_call", **fields, "call_id": action_id, **subagent}

    def _evaluate_call(
        self, session: Session, data: dict[str, Any], key: str, *, can_ask: bool, why_not: str, final: bool = False,
        can_warn: bool | None = None,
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
                session, self._call_event(data, action_id), action_id=action_id,
            )
            limits.require_policy_payload(behavior.input, behavior.properties)
        except MappingError as exc:
            session.calls.pop(key, None)
            return self._input_denial(session, data, action_id, str(exc))
        decision, violated, recorded = self._verdict(behavior)
        names = policy_names(violated)
        call = Call(
            behavior, args_digest(data.get("tool_name"), data.get("args")), "allowed", recorded, policies=violated,
        )
        session.calls[key] = call
        label = describe(behavior)
        if decision == "allow":
            logger.info("allow  %s", label)
            return self._answer("allow")
        if decision == "warn" and violated <= session.accepted:
            logger.info("allow  %s  (warning accepted for this session: %s)", label, names)
            return self._answer("allow")
        if decision == "warn":
            call.state = "warned"
            if (can_ask if can_warn is None else can_warn) and self.cfg.enforce:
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
        available = bool(approval.get("available"))
        with session.lock:
            return self._evaluate_call(
                session, data, self._key(data), can_ask=available, can_warn=available or bool(approval.get("unknown")),
                why_not=str(approval.get("reason") or "nobody can be asked"),
            )

    def _approval_response(self, data: dict[str, Any]) -> None:
        """Record what the person answered to a request that carries one of our rule keys."""
        key = str(data.get("pattern_key") or "").rpartition(RULE_KEY_PREFIX)[2]
        with self.guard:
            session = next((session for session in self.sessions.values() if key in session.calls), None)
        if session is None:
            return
        with session.lock:
            call = session.calls.get(key)
            if call is None:
                return
            passed = data.get("choice") in HUMAN_YES
            if call.state == "warned":
                outcome = "approved by the user" if passed else f"not approved ({data.get('choice')})"
                if data.get("choice") in FOR_THE_SESSION:
                    session.accepted |= call.policies
                    outcome += f", for this session: {policy_names(call.policies)}"
                logger.info("       %s  %s", describe(call.behavior), outcome)
            if call.state != "ask":
                return
            self._gate(session, call, "pass" if passed else "deny")
            if not passed:
                call.state = "denied"
                logger.info("       %s  not approved (%s)", describe(call.behavior), data.get("choice"))
                return
            # Evaluate again, so that the gate policy sees the recorded pass.
            approved = call.behavior.model_copy(update={
                "action_id": compliant_action_id(f"{call.behavior.action_id}.approved"),
            })
            decision, violated, recorded = self._verdict(approved)
            call.behavior, call.engine_recorded = approved, recorded
            if decision in {"allow", "warn"}:
                call.state = "allowed"
                logger.info("       %s  approved by the user", describe(approved))
            else:
                call.state = "denied"
                session.hard_block = True
                logger.warning("block  %s  (after approval: %s)", describe(approved), policy_names(violated))

    def _gate(self, session: Session, call: Call, decision: str) -> None:
        event = {"event": "native_gate", "approves": call.behavior.properties.get("call_id"), "decision": decision}
        self._record(self._capture(
            session, event,
            action_id=compliant_action_id(f"{call.behavior.action_id}.gate"), seq=session.next_seq(),
        ))

    def _tool_execution(self, body: dict[str, Any]) -> dict[str, Any]:
        """Hold a decided call to its decision and its arguments."""
        data = body["data"]
        session = self._session(data)
        with session.lock:
            key, call = self._find(session, data)
            if call is None:
                return self._answer("allow")  # the agent loop: pre_tool_call follows inside the middleware
            if call.state in {"ask", "denied"}:
                reason = "nobody approved it" if call.state == "ask" else "blocked by policy"
                call.state = "refused"
                return self._answer("block", reason)
            if call.digest != args_digest(data.get("tool_name"), data.get("args")):
                # No prompt can be shown at this point, so a needed approval denies.
                answer = self._evaluate_call(
                    session, data, key, can_ask=False, final=True, why_not="the call can no longer be put to the user",
                )
                if answer["decision"] != "allow":
                    call.state = "refused"
                    session.calls[key] = call
                    return answer
                call = session.calls[key]
            call.confirmed = True
            return self._answer("allow")

    def _post_tool_call(self, data: dict[str, Any]) -> None:
        session = self._session(data)
        with session.lock:
            key, call = self._find(session, data)
            session.calls.pop(key, None)
            ran = data.get("status") not in NOT_RUN and (call is None or call.state != "refused")
            if not ran:
                if call is not None and call.state == "ask":
                    self._gate(session, call, "deny")  # Hermes refused without putting it to anyone
                    logger.info("       %s  not approved", describe(call.behavior))
                return
            output = {name: data[name] for name in COMPLETION_FIELDS if data.get(name) is not None} or {"status": "ok"}
            if call is None:
                if data.get("tool_name") in CATALOG_TOOLS:
                    return
                self._record_unchecked(session, data, key, output)
                return
            completed = call.behavior
            changed = "args" in data and call.digest != args_digest(data.get("tool_name"), data["args"])
            if self.cfg.enforce and call.state in {"ask", "denied"}:
                session.hard_block = True
                logger.error("ran without the approval it needs: %s", describe(completed))
            elif changed and not call.confirmed:
                # Another plugin changed the arguments after the last check; record what ran.
                completed = self._capture(
                    session, self._call_event(data, str(completed.action_id)), action_id=completed.action_id,
                )
                logger.warning("ran with arguments changed after the check: %s", describe(completed))
            if call.engine_recorded:
                # The engine recorded the refused intent; the execution gets its own identity.
                completed = completed.model_copy(update={
                    "action_id": compliant_action_id(f"{completed.action_id}.executed"),
                })
            self._record(completed.model_copy(update={"output": output, "seq": session.next_seq()}))

    def _record_unchecked(self, session: Session, data: dict[str, Any], key: str, output: dict[str, Any]) -> None:
        """Keep the trace complete for a call that ran while this sidecar did not answer."""
        action_id = compliant_action_id(f"{key or uuid4().hex}.unchecked.{len(session.used)}")
        session.used.add(action_id)
        behavior = self._capture(session, self._call_event(data, action_id), action_id=action_id)
        logger.warning("ran without a check: %s", describe(behavior))
        self._record(behavior.model_copy(update={"output": output, "seq": session.next_seq()}))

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
        elif event == "post_approval_response":
            self._approval_response(data)
        elif event == "subagent_start":
            self._subagent_start(data)
        elif event == "subagent_stop":
            self._subagent_stop(data)
        elif event == "post_compaction":
            self._compacted(data)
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
        # A line per event would bury the decisions. A filter survives uvicorn's own logging setup.
        logging.getLogger("uvicorn.access").addFilter(lambda _record: False)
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
