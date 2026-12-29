"""Decides on tool calls and records them.

A call is decided once, at ``pre_tool_call``, which Hermes fires exactly once
per execution and treats as a refusal when it fails. ``tool_execution`` only
compares: Hermes runs it around ``pre_tool_call`` in the agent loop, where no
decision exists yet, and after it in the tool dispatcher.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import uuid4

from kyvvu_engine import Action, Behavior, PolicyResult, compliant_action_id, harness_decision
from kyvvu_templates import limits
from kyvvu_templates.limits import MappingError

from kyvvu_hermes.sessions import Call, Session, Sessions, logger

RULE_KEY_PREFIX = "kyvvu:"
HUMAN_YES = frozenset({"once", "session", "always"})
FOR_THE_SESSION = frozenset({"session", "always"})
# Hermes answers these itself. Its dispatcher reports their end without a pre_tool_call.
CATALOG_TOOLS = frozenset({"tool_search", "tool_describe", "tool_call"})
# Hermes shows the first 500 characters of a reason in a chat.
PROMPT_LIMIT = 300
NOT_RUN = frozenset({"blocked", "cancelled"})
COMPLETION_FIELDS = ("status", "result", "result_chars", "error_type", "error_message", "duration_ms")


def args_digest(tool_name: Any, args: Any) -> str:
    text = json.dumps([tool_name, args], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def call_key(data: dict[str, Any]) -> str:
    """The action identity of a tool call, stable across its hooks."""
    parts = [str(data.get(name) or "") for name in ("api_request_id", "tool_call_id")]
    return compliant_action_id(".".join(part for part in parts if part)) if parts[1] else ""


def policy_names(policies: frozenset[str]) -> str:
    return "; ".join(sorted(policies)) or "policy"


def describe(behavior: Behavior, limit: int = 80) -> str:
    """A short label of a call for the sidecar log and the approval prompt: its name and command or target."""
    properties = behavior.properties
    target = properties.get("target")
    subject = properties.get("command") or (target.get("host") if isinstance(target, dict) else "") or ""
    subject = " ".join(str(subject).split())
    return f"{behavior.step_name}: {subject[:limit - 3] + '...' if len(subject) > limit else subject}".rstrip(": ")


class ToolCalls(Sessions):
    """Evaluates each tool call, handles the answer of the user and records the result."""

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
        asked = describe(behavior, PROMPT_LIMIT)  # Hermes' own prompt names the tool and not the command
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
                return self._answer("approve", f"policy warning: {names} ({asked})", rule_key=RULE_KEY_PREFIX + key)
            logger.warning("warn   %s  (%s)", label, names)
            return {"decision": "allow", "message": f"[kyvvu] policy warning: {names}"}
        if decision == "ask" and can_ask:
            logger.info("ask    %s  (approval required: %s)", label, names)
            call.state = "ask"
            if not self.cfg.enforce:
                call.state = "allowed"
            return self._answer(
                "approve", f"approval required by policy: {names} ({asked})", rule_key=RULE_KEY_PREFIX + key)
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
                if passed or data.get("choice") == "deny":  # other answers are not from a person, such as "timeout"
                    self._gate(session, call, "pass" if passed else "deny",
                               scope="session" if data.get("choice") in FOR_THE_SESSION else "once")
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

    def _gate(self, session: Session, call: Call, decision: str, scope: str = "once") -> None:
        """Record the answer of the user to a warning or to a required approval."""
        event = {"event": "native_gate", "approves": call.behavior.properties.get("call_id"), "decision": decision,
                 "scope": scope, "policies": sorted(call.policies)}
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
                if call is not None and call.state == "warned":
                    # The engine records a call that it blocks, and here the user or Hermes stopped it.
                    self._record(call.behavior.model_copy(update={
                        "output": {"status": data["status"]}, "seq": session.next_seq(),
                    }))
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
