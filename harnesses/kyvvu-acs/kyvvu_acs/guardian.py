# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The Kyvvu Guardian: decide an ACS :class:`Hook` on a ``KyvvuRunner``.

``KyvvuGuardian`` is the :class:`~kyvvu_acs.acs.decider.Decider` the server
holds. It owns session→task state, the engine lifecycle calls (``evaluate`` /
``record`` / ``end_task``), the engine ``Action`` → :class:`AcsDecision` table,
and the ``ask`` → ``step.gate`` bookkeeping. It routes a hook by the
``lifecycle`` column of :mod:`kyvvu_acs.acs.hooks`, not by method name.

Decision table: ``allow`` → allow; ``warn`` → allow with ``kyvvu_warn``; a
``block`` whose every violated policy is ``step_requires_gate``, on a hook a
result settles, from a Guardian whose client can approve (``--ask``) → ``ask``
(an intended ``step.gate`` is registered and the step remembered); any other
``block`` → deny with ``kyvvu_block``. The only signal an ask was approved is
the ``toolCallResult`` whose ``request_id_ref`` names the asked request and
whose ``exit_status`` is ``success``. ``step_requires_gate`` lets a step through
on any passing gate in its window, and a later deny gate does not withdraw an
earlier pass, so the gate is recorded ``pass`` only when the approved step
itself is still allowed; otherwise it is recorded ``deny``. One Guardian serves
one agent; a later envelope naming another raises ``SESSION_REFUSED``.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from kyvvu_engine import (
    Action,
    ActionKind,
    Behavior,
    EvalContext,
    EvalResult,
    KyvvuConfigError,
    KyvvuRunner,
    PolicyResult,
)
from kyvvu_engine import __version__ as _ENGINE_VERSION
from kyvvu_engine.harness_decision import harness_decision
from kyvvu_engine.io.exceptions import KyvvuBlockedError
from kyvvu_templates import BehaviorTemplate
from kyvvu_templates.limits import MappingError, require_policy_payload

from kyvvu_acs import register_client_once
from kyvvu_acs.acs.decider import AcsDecision, AskDetails, DecisionMetadata, Hook
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode
from kyvvu_acs.acs.hooks import Lifecycle, closed_session, lifecycle_for
from kyvvu_acs.mapping import IGNORED_METHODS, declared_tool_names, is_message_trigger, to_behavior

# The hooks whose ask a later toolCallResult (request_id_ref) can settle.
_SETTLED_BY_RESULT = frozenset({"toolCallRequest", "protocols/MCP/tools/call"})
# Default seconds a human approver has, overridden per Guardian from config.
_DEFAULT_APPROVER_TIMEOUT = 300


@dataclass
class _TaskState:
    """Per-session task bookkeeping, keyed by ``session_id`` throughout."""

    task_id: str
    declared_agent_id: str
    seq: int = 0
    open: bool = False
    # request_id of a step awaiting its gate, → the original Behavior to
    # re-evaluate once the approving toolCallResult arrives.
    pending_gate: dict[str, Behavior] = field(default_factory=dict)
    # request_id of an allowed toolCallRequest, → the request's Behavior: its
    # result completes that step, which keeps the request's kind, verb and
    # properties (the result payload has no arguments, capability or path).
    # Any other result is recorded under its own request_id: an action_id is
    # used once, and a blocked or settled request's id is spent.
    open_requests: dict[str, Behavior] = field(default_factory=dict)

    def next_seq(self) -> int:
        """Return the next strictly-increasing sequence number."""
        self.seq += 1
        return self.seq


class KyvvuGuardian:
    """A :class:`~kyvvu_acs.acs.decider.Decider` on an in-process ``KyvvuRunner``."""

    def __init__(
        self,
        runner: KyvvuRunner,
        *,
        agent_id: str = "",
        pin_agent: bool = False,
        environment: str = "development",
        template: BehaviorTemplate | None = None,
        approver_timeout_seconds: int = _DEFAULT_APPROVER_TIMEOUT,
        approver_capable: bool = False,
    ) -> None:
        """Bind to *runner*.

        ``agent_id`` empty binds on the first envelope. ``pin_agent`` (platform
        mode) pins the Guardian to *agent_id* — the agent it registered, tied to
        the API key — so it records under that agent and treats the ``agent_id``
        an ACS harness declares as advisory, neither rebinding nor refusing.
        ``approver_capable`` (``--ask``) says whether the client can resolve an
        ``ask``; without it a gate-only block is a plain ``deny``.
        """
        register_client_once()
        self._runner = runner
        self._environment = environment
        self._template = template
        self._allowed_tools = declared_tool_names(template)
        self._approver_timeout = approver_timeout_seconds
        self._approver_capable = approver_capable
        self._lock = threading.Lock()
        self._agent_id = agent_id
        self._pin_agent = pin_agent
        self._tasks: dict[str, _TaskState] = {}

    def decide(self, hook: Hook) -> AcsDecision:
        """Decide one ACS hook.

        In platform mode the Guardian records under the agent it registered and
        treats the ``agent_id`` a harness declares as advisory. In local mode it
        binds to the first envelope's agent and refuses a later different one
        (``SESSION_REFUSED``).
        """
        with self._lock:
            agent_id = self._bind_agent(hook.agent_id)
            try:
                return self._dispatch(hook, agent_id)
            except MappingError:
                return AcsDecision(
                    decision="deny", reasoning="template mapping failed", reason_codes=["mapping_error"],
                )
            except KyvvuConfigError as exc:
                # An agent/identity mismatch inside the runner (e.g. the platform
                # serves a different agent for this key) reads as a clear
                # refusal, not the generic "internal error" the server would
                # otherwise render from an unexpected exception.
                raise AcsError(AcsErrorCode.SESSION_REFUSED, str(exc)) from exc

    def _dispatch(self, hook: Hook, agent_id: str) -> AcsDecision:
        """Route a hook to the handler for its lifecycle."""
        tail = _tail(hook)
        if tail in IGNORED_METHODS:
            # turnStart / turnEnd / preCompact / postCompact carry no AAG step
            # (mapping doc §5.4): the wire layer still writes a ContextEntry, but
            # nothing is mapped, evaluated or recorded in the engine. A bare
            # allow — never a step.unknown in the trace.
            return self._allow()
        lifecycle = lifecycle_for(tail)
        session = _target_session(hook, lifecycle)
        if self._runner.is_task_closed(session):
            # A task_id is never reused: a second end (the parent's subagentStop after
            # the child's own sessionEnd) is acknowledged, any other hook is refused.
            if lifecycle is Lifecycle.END:
                return self._allow()
            return AcsDecision(
                "deny", "Kyvvu cannot check this session anymore: its task ended or expired. Start a new session.",
                ["kyvvu_task_closed"], metadata=_metadata(0),
            )
        if lifecycle is Lifecycle.START or self._activates(hook, session):
            return self._open(hook, session, agent_id)
        if lifecycle is Lifecycle.END:
            return self._close(hook, session, agent_id)
        state = self._state_for(hook, agent_id)
        if lifecycle is Lifecycle.RESULT:
            return self._record_result(hook, state, agent_id)
        return self._step(hook, state, agent_id)

    def _activates(self, hook: Hook, session: str) -> bool:
        """Whether *hook* is a non-message ``agentTrigger`` opening its session's task.

        With no task open such a trigger is that task's ``task.start``, evaluated
        like ``sessionStart`` so a policy may refuse the activation (a refused
        opener is not recorded). With the task open it is an ordinary step: an
        inbound ``step.message`` on the ``trigger_type`` channel. Any other first
        hook opens the task implicitly.
        """
        state = self._tasks.get(session)
        payload = hook.payload if isinstance(hook.payload, dict) else {}
        return (_tail(hook) == "agentTrigger" and not is_message_trigger(payload)
                and (state is None or not state.open))

    def _bind_agent(self, envelope_agent: str) -> str:
        """Return the agent to record under for this envelope.

        Pinned (platform mode): always the registered agent — the declared
        ``agent_id`` is advisory, never rebinds, never refused. Unpinned (local
        mode): bind on the first envelope, then refuse a later different agent.
        """
        if self._pin_agent:
            return self._agent_id
        # Kyvvu agent-id grammar, with a non-empty id required for local binding.
        if re.fullmatch(r"[A-Za-z0-9._:-]{1,255}", envelope_agent) is None:
            raise AcsError(
                AcsErrorCode.SESSION_REFUSED,
                "Local agent_id must use letters, digits and . _ : - (1-255 characters).",
            )
        if not self._agent_id:
            self._agent_id = envelope_agent
            return self._agent_id
        if envelope_agent != self._agent_id:
            raise AcsError(
                AcsErrorCode.SESSION_REFUSED,
                f"This Guardian serves agent {self._agent_id!r}; envelope names "
                f"{envelope_agent!r}. One Guardian serves one agent.",
            )
        return self._agent_id

    def close(self) -> None:
        """Flush the trace on shutdown so an interrupted session is not lost.

        A session that never sent its end boundary leaves its task's steps in
        the runner's buffer; stopping the Guardian must still ship them. This
        ends every open task — handing its buffered steps to the exporter — and
        then flushes, waiting for the platform write. Best-effort: shutdown
        never raises. The wire layer calls this from the server's shutdown.
        """
        with self._lock:
            open_tasks = [s for s in self._tasks.values() if s.open]
            self._tasks.clear()
        for state in open_tasks:
            try:
                # Record a closing boundary before end_task so the session shows
                # as ended, not perpetually RUNNING. end_task() flushes but does
                # not emit a boundary of its own; it abandons the open intents
                # recording task.end does not.
                self._runner.record(self._task_end(state), self._context(self._agent_id, state.task_id))
                self._runner.end_task(state.task_id, self._agent_id)
            except Exception:  # noqa: BLE001,S110 — shutdown flush is best-effort.
                pass
        try:
            self._runner.flush()
        except Exception:  # noqa: BLE001,S110 — shutdown flush is best-effort.
            pass

    def _task_end(self, state: _TaskState) -> Behavior:
        """Build the ``task.end`` boundary that closes a session on shutdown."""
        return Behavior(
            agent_id=self._agent_id, task_id=state.task_id, seq=state.next_seq(),
            kind=ActionKind.task_end, verb=None, step_name=ActionKind.task_end.value,
            input=None, output=None, properties={"acs": {"agent_id": state.declared_agent_id}},
            meta={"acs.closed_by": "guardian_shutdown"},
        )

    def _state_for(self, hook: Hook, agent_id: str) -> _TaskState:
        """Return the task state for *session_id*, opening it on first sight (ACS §8)."""
        session_id = hook.session_id
        state = self._tasks.get(session_id)
        if state is None:
            state = _TaskState(session_id, declared_agent_id=hook.agent_id)
            self._tasks[session_id] = state
        if not state.open:
            self._record_task_start(hook, state, agent_id, parent_task_id=None)
        return state

    def _context(self, agent_id: str, task_id: str) -> EvalContext:
        """Build the :class:`EvalContext` every runner call needs."""
        return EvalContext(
            agent_id=agent_id, task_id=task_id, environment=self._environment,
            agent_allowed_tools=self._allowed_tools,
        )

    def _task_start(self, hook: Hook, state: _TaskState, agent_id: str, *, parent_task_id: str | None) -> Behavior:
        """Build a ``task.start`` ``Behavior`` for *state*."""
        return to_behavior(
            hook, self._template, agent_id=agent_id, task_id=state.task_id,
            seq=state.next_seq(), lifecycle="open", parent_task_id=parent_task_id,
        )

    def _record_task_start(self, hook: Hook, state: _TaskState, agent_id: str, *, parent_task_id: str | None) -> None:
        """Record a ``task.start`` for *state* and mark it open (no evaluation)."""
        self._runner.record(self._task_start(hook, state, agent_id, parent_task_id=parent_task_id),
                             self._context(agent_id, state.task_id))
        state.open = True

    def _gate(self, hook: Hook, state: _TaskState, agent_id: str, request_id: str, *, decision: str | None) -> Behavior:
        """Build the ``step.gate`` for *request_id*: intended (``None``), or ``pass`` / ``deny``."""
        from kyvvu_acs.mapping.mapper import to_gate

        return to_gate(
            hook, self._template, agent_id=agent_id, task_id=state.task_id, seq=state.next_seq(),
            request_id=request_id, decision=decision,
        )

    def _open(self, hook: Hook, child: str, agent_id: str) -> AcsDecision:
        """Open session *child*'s task (evaluated so a policy may refuse or warn)."""
        payload = hook.payload if isinstance(hook.payload, dict) else {}
        parent = _str(payload.get("parent_session_id")) or None
        state = self._tasks.get(child)
        if state is None:
            state = _TaskState(child, declared_agent_id=hook.agent_id)
            self._tasks[child] = state
        if state.open:
            return self._allow()
        context = self._context(agent_id, state.task_id)
        started = time.monotonic()
        try:
            result = self._runner.evaluate(self._task_start(hook, state, agent_id, parent_task_id=parent), context)
        except KyvvuBlockedError as blocked:
            self._tasks.pop(child, None)
            return self._from_result(blocked.result, _elapsed_ms(started))
        elapsed = _elapsed_ms(started)
        self._runner.record(self._task_start(hook, state, agent_id, parent_task_id=parent), context)
        state.open = True
        return self._from_result(result, elapsed)

    def _close(self, hook: Hook, target: str, agent_id: str) -> AcsDecision:
        """Record the end boundary of session *target* and evict its task; answer allow."""
        state = self._tasks.get(target)
        if state is None or not state.open:
            state = state or _TaskState(target, declared_agent_id=hook.agent_id)
            self._tasks[target] = state
            if not state.open:
                self._record_task_start(hook, state, agent_id, parent_task_id=None)
        end = to_behavior(
            hook, self._template, agent_id=agent_id, task_id=state.task_id, seq=state.next_seq()
        )
        context = self._context(agent_id, state.task_id)
        self._runner.record(end, context)
        self._runner.end_task(state.task_id, agent_id)
        self._tasks.pop(target, None)
        return self._allow()

    def _step(self, hook: Hook, state: _TaskState, agent_id: str) -> AcsDecision:
        """Evaluate a decision-eligible step and record its outcome."""
        behavior = to_behavior(hook, self._template, agent_id=agent_id, task_id=state.task_id, seq=state.next_seq())
        behavior = behavior.model_copy(
            update={"action_id": hook.request_id or None, "properties": {
                **behavior.properties, "call_id": hook.request_id or behavior.action_id,
            }}
        )
        context = self._context(agent_id, state.task_id)
        started = time.monotonic()
        require_policy_payload(behavior.input, behavior.properties)
        try:
            result = self._runner.evaluate(behavior, context)
        except KyvvuBlockedError as blocked:
            return self._on_block(hook, state, agent_id, behavior, blocked.result,
                                  _elapsed_ms(started))
        elapsed = _elapsed_ms(started)
        # A toolCallRequest is settled later by its matching toolCallResult;
        # every other eligible step has no result hook, so record it now.
        if _tail(hook) == "toolCallRequest":
            state.open_requests[hook.request_id] = behavior
        elif result.recorded_seq is None:
            self._runner.record(behavior.model_copy(update={"output": {"status": "ok"}}), context)
        return self._from_result(result, elapsed)

    def _on_block(
        self, hook: Hook, state: _TaskState, agent_id: str,
        behavior: Behavior, result: EvalResult, elapsed_ms: int,
    ) -> AcsDecision:
        """Render a blocked step: ``ask`` (registering an intended gate) or ``deny``.

        Only an ask the client can resolve, on a hook a result can settle, goes
        out; any other gate-only block is a plain deny with nothing pending.
        """
        if not (self._approver_capable and _tail(hook) in _SETTLED_BY_RESULT and _is_gate_only(result)):
            return self._from_result(result, elapsed_ms)
        gate = self._gate(hook, state, agent_id, hook.request_id, decision=None)
        try:
            self._runner.evaluate(gate, self._context(agent_id, state.task_id))
        except KyvvuBlockedError as gate_blocked:
            return self._from_result(gate_blocked.result, elapsed_ms)
        state.pending_gate[hook.request_id] = behavior
        return self._ask(result, elapsed_ms)

    def _record_result(self, hook: Hook, state: _TaskState, agent_id: str) -> AcsDecision:
        """Record an after-the-fact hook as a completed step; a gate-settling result settles its gate."""
        payload = hook.payload if isinstance(hook.payload, dict) else {}
        is_result = _tail(hook) == "toolCallResult"
        ref = _str(payload.get("request_id_ref"))
        context = self._context(agent_id, state.task_id)

        if is_result and ref in state.pending_gate:
            self._settle_gate(hook, state, agent_id, ref, state.pending_gate.pop(ref), context)
            return self._allow()

        behavior = to_behavior(hook, self._template, agent_id=agent_id, task_id=state.task_id, seq=state.next_seq())
        # A RESULT hook is a completed step; a step.* record needs an output.
        output = behavior.output if behavior.output is not None else {"status": "ok"}
        if is_result and payload.get("exit_status") in {"failure", "blocked"}:
            output = {**(output if isinstance(output, dict) else {"raw": output}), "status": "failed"}
        request = state.open_requests.pop(ref, None) if is_result else None
        if request is not None:
            completed = request.model_copy(update={
                "seq": behavior.seq, "output": output, "timestamp": behavior.timestamp,
            })
        else:
            completed = behavior.model_copy(update={
                "action_id": hook.request_id or None, "output": output,
            })
        self._runner.record(completed, context)
        return self._allow()

    def _settle_gate(
        self, hook: Hook, state: _TaskState, agent_id: str,
        ref: str, original: Behavior, context: EvalContext,
    ) -> None:
        """Settle the gate of an asked request from its result hook.

        ``pass`` — and the approved step recorded — only when the request ran
        (``exit_status: success``) and the approved step is still allowed with
        the approval in place. Otherwise the gate is recorded ``deny``, and an
        approved step that now blocks is evaluated after it, so the runner
        records the block. The result hook is audit-only: nothing here raises.
        """
        payload = hook.payload if isinstance(hook.payload, dict) else {}
        approved = original.model_copy(update={
            "seq": state.next_seq(), "action_id": f"{ref}.approved", "output": None,
        })
        ran = payload.get("exit_status") == "success"
        if not (ran and self._approval_clears(approved, context)):
            self._runner.record(self._gate(hook, state, agent_id, ref, decision="deny"), context)
            if ran:
                self._evaluate_quietly(approved, context)
            return
        self._runner.record(self._gate(hook, state, agent_id, ref, decision="pass"), context)
        if not self._evaluate_quietly(approved, context):
            return
        output = to_behavior(
            hook, self._template, agent_id=agent_id, task_id=state.task_id, seq=state.next_seq(),
        ).output
        self._runner.record(
            approved.model_copy(update={
                "seq": state.next_seq(), "output": output or {"status": "ok"},
                "timestamp": datetime.fromisoformat(hook.timestamp),
            }), context,
        )

    def _approval_clears(self, approved: Behavior, context: EvalContext) -> bool:
        """Whether *approved* is allowed once its approval gate passes, judged without recording.

        A pass, once recorded, cannot be withdrawn, so the approved step is
        judged before it: still a live intent (the runner's clock-skew bound on
        its original timestamp), and blocked by nothing but gate requirements,
        which the approval satisfies. ``KyvvuRunner`` has no side-effect-free
        evaluation — ``evaluate`` records a block — so this reads the policy
        engine the runner holds; the runner's own ``evaluate`` follows the pass.
        """
        try:
            self._runner._check_clock_skew(approved)
        except ValueError:
            return False
        preview = self._runner._engine.evaluate(approved.with_checked_payloads(), context)
        return preview.action != Action.block or _is_gate_only(preview)

    def _evaluate_quietly(self, behavior: Behavior, context: EvalContext) -> bool:
        """Evaluate *behavior* on the runner; ``False`` if it blocked (recorded there) or was refused."""
        try:
            self._runner.evaluate(behavior, context)
        except (KyvvuBlockedError, ValueError):
            return False
        return True

    def _from_result(self, result: EvalResult, elapsed_ms: int) -> AcsDecision:
        """Render an :class:`EvalResult` into an ``allow`` / ``warn`` / ``deny``."""
        fired = [p for p in result.policies if p.violated]
        refs = [_policy_reference(p) for p in fired]
        meta = _metadata(elapsed_ms)
        decision = harness_decision(result.action, result.policies, can_show_warning=True)
        if decision in ("ask", "deny"):
            return AcsDecision("deny", _block_reasoning(result, fired), ["kyvvu_block"], refs, meta)
        if decision == "warn":
            return AcsDecision("allow", _warn_reasoning(fired), ["kyvvu_warn"], refs, meta)
        return AcsDecision("allow", policy_references=refs, metadata=meta)

    def _ask(self, result: EvalResult, elapsed_ms: int) -> AcsDecision:
        """Render a gate-only block into an ``ask``."""
        fired = [p for p in result.policies if p.violated]
        reasoning = _block_reasoning(result, fired)
        return AcsDecision(
            "ask", reasoning, ["kyvvu_gate_required"],
            [_policy_reference(p) for p in fired], _metadata(elapsed_ms),
            AskDetails(
                approver={"type": "human", "id": "harness"},
                question=reasoning,
                timeout_seconds=self._approver_timeout,
                timeout_disposition="deny",
            ),
        )

    @staticmethod
    def _allow() -> AcsDecision:
        """A bare allow for a boundary/recorded hook (no policy verdict)."""
        return AcsDecision("allow", metadata=_metadata(0))


def _metadata(elapsed_ms: int) -> DecisionMetadata:
    """The deterministic evaluator metadata every decision carries."""
    return DecisionMetadata("deterministic", _ENGINE_VERSION, elapsed_ms)


def _tail(hook: Hook) -> str:
    """The method tail, with any ``steps/`` prefix stripped."""
    return hook.method[len("steps/"):] if hook.method.startswith("steps/") else hook.method


def _target_session(hook: Hook, lifecycle: Lifecycle) -> str:
    """The session whose task *hook* acts on.

    An end names the session it closes (a ``subagentStop`` names the child); a
    ``subagentStart`` names the child it opens; every other hook acts on its own.
    """
    closed = closed_session(hook.method, hook.session_id, hook.payload)
    if closed is not None:
        return closed
    payload = hook.payload if isinstance(hook.payload, dict) else {}
    if lifecycle is Lifecycle.START:
        return _str(payload.get("subagent_session_id")) or hook.session_id
    return hook.session_id


def _is_gate_only(result: EvalResult) -> bool:
    """Whether every violated policy in *result* is a gate requirement."""
    return bool(harness_decision(result.action, result.policies, can_show_warning=True) == "ask")


def _policy_reference(policy: PolicyResult) -> dict[str, Any]:
    """Build one ``policy_references`` entry with non-empty string ids."""
    name = policy.name or ""
    policy_id = str(policy.policy_id) if policy.policy_id is not None else (f"name:{name}" if name else "unknown")
    return {
        "policy_id": policy_id, "policy_name": name or policy_id,
        "rule_id": policy.rule_type, "policy_version": policy.manifest_name or "",
    }


def _block_reasoning(result: EvalResult, fired: list[PolicyResult]) -> str:
    """Word a block like kyvvu-claude does, for a uniform message."""
    if fired:
        return f"Blocked by policy: {fired[0].name} ({fired[0].severity}). Risk score: {result.risk_score:.2f}"
    return f"Blocked by policy. Risk score: {result.risk_score:.2f}"


def _warn_reasoning(fired: list[PolicyResult]) -> str:
    """Name the policies that fired on a warn."""
    return f"Warning from policy: {', '.join(p.name for p in fired)}" if fired else "Warning from policy"


def _elapsed_ms(started: float) -> int:
    """Milliseconds elapsed since *started*, non-negative."""
    return max(0, int((time.monotonic() - started) * 1000))


def _str(value: Any) -> str:
    """*value* if it is a string, else ``""``."""
    return value if isinstance(value, str) else ""
