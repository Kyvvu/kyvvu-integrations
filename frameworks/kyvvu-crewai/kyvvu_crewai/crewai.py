# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""CrewAI integration for Kyvvu.

Maps CrewAI calls and event bus events to the v0.05 atomic behavior vocabulary
via :class:`FrameworkAdapter`. Synchronous before-call hooks enforce tool and
model policies; event handlers record task boundaries and messages.

CrewAI's hierarchy (Crew -> Agent -> Task -> Tool/LLM) is flattened into
Kyvvu's behavioral trace.  One ``task.start`` / ``task.end`` per crew
kickoff — CrewAI Tasks and Agents appear as metadata on steps, not as
separate behaviors.

Typical usage::

    from kyvvu import Kyvvu
    from kyvvu_crewai import KyvvuCrewAIListener

    kv = Kyvvu(api_url="http://...", api_key="KvKey-...", agent_key="bot")
    kv.register_agent(name="Research Crew")

    listener = KyvvuCrewAIListener(kv)
    # The listener registers CrewAI call hooks and event handlers.
    result = listener.kickoff(crew)

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from importlib import import_module
from threading import Event, RLock
from typing import Any, ClassVar, Dict, Iterator, List, Mapping, Optional, Sequence

from kyvvu import (
    ActionKind, Behavior, FrameworkAdapter, GateDenied, Kyvvu, KyvvuBlockedError,
    KyvvuConfigError, default_template,
)
from kyvvu_engine import harness_decision

try:
    from crewai.events import (
        AgentExecutionCompletedEvent,
        AgentExecutionErrorEvent,
        AgentExecutionStartedEvent,
        BaseEventListener,
        CrewKickoffCompletedEvent,
        CrewKickoffFailedEvent,
        CrewKickoffStartedEvent,
        FlowStartedEvent,
        LLMCallFailedEvent,
        LLMCallStartedEvent,
        TaskCompletedEvent,
        TaskFailedEvent,
        TaskStartedEvent,
        ToolUsageErrorEvent,
        ToolUsageStartedEvent,
    )
except ImportError as exc:
    raise ImportError(
        "crewai is required for KyvvuCrewAIListener. "
        "Install with: pip install kyvvu-crewai"
    ) from exc

from crewai.utilities.string_utils import sanitize_tool_name

logger: logging.Logger = logging.getLogger(__name__)

__all__ = ["KyvvuCrewAIListener"]


@dataclass
class _CrewScope:
    blocked_exception: Optional[KyvvuBlockedError] = None
    finished: Event = field(default_factory=Event)
    governed: bool = False
    completed_run: Optional[_CrewRun] = None
    crew_name: str = "crew"


@dataclass
class _CrewRun:
    task_id: str
    scope: Optional[_CrewScope] = None
    blocked_exception: Optional[KyvvuBlockedError] = None
    abort_exception: Optional[Exception] = None
    approvals: dict[int, tuple[Any, Behavior]] = field(default_factory=dict)
    agent_role: Optional[str] = None
    task_description: Optional[str] = None

    @property
    def blocked(self) -> bool:
        return self.blocked_exception is not None


try:
    from crewai.events import event_context as _event_context

    _EVENT_CONTEXT_CONFIG: Any = _event_context._event_context_config
    _DEFAULT_EVENT_CONTEXT_CONFIG: Any = _event_context._default_config
    _MISMATCH_WARN: Any = _event_context.MismatchBehavior.WARN
    _MISMATCH_SILENT: Any = _event_context.MismatchBehavior.SILENT
except (ImportError, AttributeError):  # pragma: no cover - a CrewAI without it
    _EVENT_CONTEXT_CONFIG = None


class _QuietUnwindConfig:
    """CrewAI's event-context config, silent on pairing once a kickoff is blocked.

    A block aborts the crew from inside an agent step, and CrewAI then closes
    the task and crew scopes without the agent's own closing event, printing
    ``[CrewAIEventsBus] Warning: Event pairing mismatch`` twice. Those
    lines follow from the block, which the caller already receives as
    CrewAI's ``HookAborted``, with the engine error as its cause. Before a block, and for any setting other than
    CrewAI's default ``WARN`` (``RAISE`` included), this answers exactly what
    the config it wraps answers.
    """

    def __init__(self, base: Any, scope: _CrewScope) -> None:
        self._base = base
        self._scope = scope

    @property
    def max_stack_depth(self) -> Any:
        return self._base.max_stack_depth

    def _quiet(self, behavior: Any) -> Any:
        if self._scope.blocked_exception is not None and behavior == _MISMATCH_WARN:
            return _MISMATCH_SILENT
        return behavior

    @property
    def mismatch_behavior(self) -> Any:
        return self._quiet(self._base.mismatch_behavior)

    @property
    def empty_pop_behavior(self) -> Any:
        return self._quiet(self._base.empty_pop_behavior)


def _quiet_unwind_after_block(scope: _CrewScope) -> Any:
    """Install :class:`_QuietUnwindConfig` for *scope*; return the reset token."""
    if _EVENT_CONTEXT_CONFIG is None:
        return None
    base = _EVENT_CONTEXT_CONFIG.get() or _DEFAULT_EVENT_CONTEXT_CONFIG
    return _EVENT_CONTEXT_CONFIG.set(_QuietUnwindConfig(base, scope))


def _extract_tools_from_crew(crew: Any) -> List[str]:
    """Extract tool names from a crew's agents' tool lists.

    Args:
        crew: A CrewAI ``Crew`` instance.

    Returns:
        Sorted list of unique tool name strings (may be empty).
    """
    tool_names: List[str] = []
    try:
        agents = getattr(crew, "agents", []) or []
        for agent in agents:
            tools = getattr(agent, "tools", None) or []
            for t in tools:
                name = getattr(t, "name", None) or str(t)
                tool_names.append(name)
    except Exception as exc:
        logger.debug("KyvvuCrewAIListener: tool extraction failed: %s", exc)
    return sorted(set(tool_names))


def _needs_only_approval(error: Exception) -> bool:
    """Whether a passed gate is all that the blocked step was missing."""
    return isinstance(error, KyvvuBlockedError) and harness_decision(
        error.result.action, error.result.policies, can_show_warning=True,
    ) == "ask"


def _rule_result_on_message(rule_type: str, params: Mapping[str, Any]) -> Optional[bool]:
    """Return a known rule result for message POST, or None when data matters."""
    if rule_type == "current_is":
        if params.get("kind") != ActionKind.step_message.value or params.get("verb") not in (None, "POST"):
            return False
        return None if params.get("property_filter") else True
    if rule_type == "not":
        child = params.get("condition", {})
        result = _rule_result_on_message(child.get("rule_type", ""), child.get("params", {}))
        return None if result is None else not result
    if rule_type in ("all_of", "any_of"):
        conditions = params.get("conditions", [])
        results = [
            _rule_result_on_message(child.get("rule_type", ""), child.get("params", {}))
            for child in conditions if isinstance(child, dict)
        ]
        if rule_type == "all_of":
            return False if False in results else (True if all(result is True for result in results) else None)
        return True if True in results else (False if all(result is False for result in results) else None)
    return None


# BaseEventListener is untyped in CrewAI.
class KyvvuCrewAIListener(FrameworkAdapter, BaseEventListener):  # type: ignore[misc,unused-ignore]
    """CrewAI listener with synchronous call and final-message enforcement.

    Subscribes to CrewAI's event bus and maps events to the v0.05
    behavioral vocabulary.  One Kyvvu task per crew kickoff.  Agent and
    Task events are metadata enrichments on subsequent steps.

    Args:
        kyvvu: A configured :class:`~kyvvu.core.Kyvvu` instance.
        template: A :class:`BehaviorTemplate` (replaces the built-in and governs
            both steps and task boundaries), or the default
            :data:`kyvvu.default_template`. ``None`` is refused.
        extract_tools: When ``True`` and a ``crew`` is provided, inspect
            the crew's agents for their tools and pass them to
            ``register_agent(declared_tools=[...])``.
        crew: Optional CrewAI ``Crew`` instance used for tool extraction.

    Example::

        kv = Kyvvu(api_url="...", api_key="KvKey-...", agent_key="bot")
        kv.register_agent(name="Research Crew")
        listener = KyvvuCrewAIListener(kv, extract_tools=True, crew=my_crew)
        result = listener.kickoff(my_crew)
    """

    template_name: str = "crewai"
    template_package: str = "kyvvu_crewai.templates"
    example_package: str = "kyvvu_crewai"

    def tool_is_declared(self, name: str, declarations: frozenset[str]) -> bool:
        """Check whether a declared tool has the normalized name."""
        return any(sanitize_tool_name(declared) == name for declared in declarations)

    #: The boundaries this listener opens. The template must match each of
    #: them, checked at construction.
    boundary_contexts: ClassVar[Mapping[ActionKind, Sequence[Dict[str, Any]]]] = {
        ActionKind.task_start: ({"event": "crew_kickoff_started"},),
        ActionKind.task_end: ({"event": "crew_kickoff_completed"},),
        ActionKind.task_error: ({"event": "crew_kickoff_failed", "kind": "task.error"},),
    }

    def __init__(
        self,
        kyvvu: "Kyvvu",
        template: object = default_template,
        extract_tools: bool = False,
        crew: Any = None,
    ) -> None:
        """Attach governance hooks and optionally extract tools from the crew."""
        try:
            hooks = import_module("crewai.hooks")
        except ImportError as exc:
            raise KyvvuConfigError("CrewAI before-call hooks are required for enforcement") from exc
        for kind in ("tool", "llm"):
            for phase in ("before", "after"):
                name = f"register_{phase}_{kind}_call_hook"
                if not callable(getattr(hooks, name, None)):
                    raise KyvvuConfigError(f"CrewAI {kind} call hook {name} is required for enforcement")
        if not callable(getattr(hooks, "HookAborted", None)):
            raise KyvvuConfigError("CrewAI HookAborted is required for enforcement")

        FrameworkAdapter.__init__(self, kyvvu, template)

        self._run_lock = RLock()
        self._runs: Dict[str, _CrewRun] = {}
        self._event_runs: Dict[str, str] = {}
        # event_id -> parent event_id, for events handled before their parent.
        self._event_parents: Dict[str, str] = {}
        self._task_runs: Dict[str, str] = {}
        self._current_run: ContextVar[Optional[str]] = ContextVar(
            f"kyvvu_crewai_run_{id(self)}", default=None
        )
        self._scope: ContextVar[Optional[_CrewScope]] = ContextVar(
            f"kyvvu_crewai_scope_{id(self)}", default=None
        )
        self._last_run: Optional[str] = None
        # Retained for callers of the single-run listener interface.
        self._crew_task_id: Optional[str] = None

        # Hook pairs stay in their caller's context, including parallel calls.
        # A refused call has a message for the model instead of a token.
        self._tool_hook_runs: ContextVar[tuple[tuple[str, Token[Optional[str]] | str], ...]] = ContextVar(
            f"kyvvu_crewai_tool_runs_{id(self)}", default=()
        )
        self._llm_hook_runs: ContextVar[tuple[str, ...]] = ContextVar(
            f"kyvvu_crewai_llm_runs_{id(self)}", default=()
        )

        # Keep the original block for callers and reject any later calls.
        self._blocked: bool = False
        self._blocked_error: Optional[str] = None
        self._blocked_exception: Optional[KyvvuBlockedError] = None

        BaseEventListener.__init__(self)
        self._hook_aborted = hooks.HookAborted
        from ._dispatch import install

        install()
        hooks.register_before_tool_call_hook(self._before_tool_call)
        hooks.register_after_tool_call_hook(self._after_tool_call)
        hooks.register_before_llm_call_hook(self._before_llm_call)
        hooks.register_after_llm_call_hook(self._after_llm_call)

        if extract_tools and crew is not None:
            tools = _extract_tools_from_crew(crew)
            if tools:
                self.kv.set_declared_tools(tools)
                logger.debug(
                    "KyvvuCrewAIListener: extracted tools: %s", tools
                )

    @contextmanager
    def run_scope(self) -> Iterator[_CrewScope]:
        """Keep a kickoff's policy decision with its caller, including async callers."""
        scope = _CrewScope()
        token = self._scope.set(scope)
        quiet = _quiet_unwind_after_block(scope)
        try:
            yield scope
        finally:
            if quiet is not None:
                _EVENT_CONTEXT_CONFIG.reset(quiet)
            self._scope.reset(token)

    def kickoff(self, crew: Any, inputs: Optional[Dict[str, Any]] = None) -> Any:
        """Run a crew and enforce its final message before returning it."""
        with self.run_scope() as scope:
            scope.governed = True
            try:
                result = crew.kickoff(inputs=inputs)
            except self._hook_aborted:
                # Keep CrewAI's native veto and the original policy cause.
                raise
            except Exception:
                if scope.blocked_exception is not None:
                    raise self._abort(scope.blocked_exception) from scope.blocked_exception
                raise
            if not scope.finished.wait(timeout=5):
                raise TimeoutError("CrewAI kickoff callback did not finish")
            if scope.blocked_exception is not None:
                raise self._abort(scope.blocked_exception) from scope.blocked_exception
            run = scope.completed_run
            if run is None:
                raise KyvvuConfigError("CrewAI kickoff did not report a completed run")

            task_id = run.task_id
            response = str(result) if result is not None else None
            msg_context = {"event": "on_message_out", "name": "crew_output", "task_id": task_id}
            msg_input = {"outputs": response} if response is not None else {}
            msg_output = {"status": "success"}
            if response is not None:
                msg_output["result"] = response[:2000]
            msg_run_id = str(uuid.uuid4())
            try:
                self.emit_step(msg_context, input_data=msg_input, step_run_id=msg_run_id)
                self.record_step(msg_run_id, output=msg_output)
            except Exception as exc:
                blocked_context = {"event": "crew_kickoff_failed", "name": scope.crew_name}
                error = exc
                self.safe_end_task(
                    task_id,
                    lambda: self.emit_task_error(blocked_context, error, task_id=task_id),
                )
                if isinstance(exc, KyvvuBlockedError):
                    raise self._abort(exc) from exc
                raise
            else:
                context = {"event": "crew_kickoff_completed", "name": scope.crew_name}
                self.safe_end_task(
                    task_id,
                    lambda: self.emit_task_end(context, task_id=task_id),
                )
                if self._was_evicted(task_id):
                    raise KyvvuConfigError(
                        f"task {task_id!r} expired before the crew finished, so its answer is withheld"
                    )
                return result
            finally:
                self._finish_run(run)

    _ANCESTRY_FIELDS: ClassVar[tuple[str, ...]] = (
        "started_event_id", "parent_event_id", "triggered_by_event_id",
    )

    def _mapped_ancestor(self, event_id: Optional[str]) -> Optional[str]:
        """The run of *event_id* or of its nearest mapped ancestor. Holds the lock."""
        seen: set[str] = set()
        while event_id and event_id not in seen:
            run_id = self._event_runs.get(event_id)
            if run_id is not None:
                return run_id
            seen.add(event_id)
            event_id = self._event_parents.get(event_id)
        return None

    def _run_for_event(self, event: Any, *, warn: bool = False) -> Optional[_CrewRun]:
        """Resolve an event through its kickoff or an already seen ancestor.

        CrewAI runs synchronous handlers on a thread pool, so an event can be
        handled before its parent: an ``AgentExecutionStartedEvent`` before
        the ``TaskStartedEvent`` it belongs to, for instance. Every event's
        link to its parent is therefore kept even when it does not resolve
        yet, and a later event walks those links up to its kickoff.

        Args:
            event: A CrewAI event.
            warn: Log when no kickoff owns the event. Only the kickoff's own
                completion and failure ask for it: they close a task, and
                losing one is worth a line. The other events only carry
                metadata or extend the ancestry; tool and model calls are
                enforced by the before-call hooks, which refuse an
                unattributable call themselves. A warning on them was noise,
                logged on successful governed runs.
        """
        own_id = getattr(event, "event_id", None)
        with self._run_lock:
            parent = next((str(getattr(event, f)) for f in self._ANCESTRY_FIELDS
                           if getattr(event, f, None)), None)
            if own_id and parent:
                self._event_parents[str(own_id)] = parent
            for field in (*self._ANCESTRY_FIELDS, "event_id"):
                event_id = getattr(event, field, None)
                run_id = self._mapped_ancestor(str(event_id)) if event_id else None
                if run_id is not None:
                    if own_id:
                        self._event_runs[str(own_id)] = run_id
                    self._current_run.set(run_id)
                    return self._runs.get(run_id)
            # Synchronous producers may omit parent IDs, but their kickoff
            # and call events still run in the same caller context.
            current_id = self._current_run.get()
            current = self._runs.get(current_id) if current_id else None
            if (parent is None
                    and current is not None and self.task_is_open(current.task_id)
                    and sum(self.task_is_open(run.task_id) for run in self._runs.values()) == 1):
                if own_id and current_id:
                    self._event_runs[str(own_id)] = current_id
                return current
            if warn:
                logger.warning(
                    "CrewAI event has no live kickoff: %s %s",
                    type(event).__name__, own_id or "",
                )
            self._current_run.set(None)
            return None

    def _run_in_caller(self, *, flush: bool) -> Optional[_CrewRun]:
        """The kickoff that synchronous code on this thread is running inside.

        Shared by the before-call hooks and :meth:`gate`: both are called by
        CrewAI from inside a run, on the thread that runs the CrewAI task,
        and resolve it the same way. CrewAI keeps its event scope in that
        thread's context, so the innermost open event (or the last one
        emitted) is resolved through the ancestry the event handlers map.
        A ``listener.kickoff()`` caller's run scope is the next answer.
        With *flush*, events still queued on CrewAI's handler pool
        are handled first and the lookup retried, and a lone open kickoff is
        taken as a last resort: CrewAI can put an internal flow event that
        is never published to listeners between a kickoff and its calls.

        Returns:
            The run, or ``None`` when no live kickoff can be attributed.
        """
        scope_id = None
        try:
            from crewai.events.event_context import get_current_parent_id, get_last_event_id
            scope_id = get_current_parent_id() or get_last_event_id()
        except ImportError:
            pass  # The synchronous event-bus stub has no event scope.
        with self._run_lock:
            run_id = self._mapped_ancestor(scope_id) if scope_id else self._current_run.get()
            if run_id is None and self._scope.get() is not None:
                run_id = next(
                    (candidate for candidate, run in self._runs.items()
                     if run.scope is self._scope.get()), None
                )
        if run_id is None and flush:
            from crewai.events import crewai_event_bus
            crewai_event_bus.flush(timeout=5)
            with self._run_lock:
                run_id = self._mapped_ancestor(scope_id) if scope_id else self._current_run.get()
                if run_id is None and len(self._runs) == 1:
                    candidate_id, candidate = next(iter(self._runs.items()))
                    if (self.task_is_open(candidate.task_id)
                            or candidate.abort_exception is not None
                            or candidate.blocked_exception is not None):
                        run_id = candidate_id
        with self._run_lock:
            run = self._runs.get(run_id) if run_id else None
        if run is not None:
            self._current_run.set(run_id)
        return run

    def _run_for_hook(self, call: Any) -> _CrewRun:
        """CrewAI keeps the event scope on the hook's calling thread."""
        run = self._run_in_caller(flush=getattr(call, "crew", None) is not None)
        scope = self._scope.get()
        if scope is not None and scope.blocked_exception is not None:
            raise self._abort(scope.blocked_exception) from scope.blocked_exception
        if run is None:
            logger.warning("CrewAI call has no live kickoff: %s", getattr(call, "tool_name", "llm"))
            raise self._hook_aborted("CrewAI call has no attributable kickoff")
        return run

    def gate(
        self,
        name: str,
        *,
        decision: str,
        kind: str = "human",
        **properties: Any,
    ) -> None:
        """Record a completed ``step.gate`` in the running kickoff's task.

        Call it from code CrewAI runs during a kickoff: a task guardrail, a
        task callback, or a tool. The gate is written into the Kyvvu
        task of the kickoff that code belongs to, resolved the way the
        listener attributes that kickoff's tool and model calls, so
        concurrent kickoffs each record into their own task.

        A passing gate after the last model call and before the crew's
        answer is delivered is what the example manifest's two EU AI Act
        Article 50 policies ask for: the point where your application marks
        the content as AI-generated and discloses that an AI produced it. A
        task guardrail runs exactly there::

            def disclose(output):
                listener.gate("ai_disclosure", kind="guardrail", decision="pass")
                return True, output

            Task(..., guardrail=disclose)

        Recording ``decision="deny"`` does not stop anything by itself: it
        is a decision on the record, and a denied gate satisfies no policy
        that requires a gate. A guardrail that wants CrewAI to retry or stop
        must also return its failure result, ``(False, "reason")``.

        Args:
            name: The gate's step name (1-255 characters, no control
                characters).
            decision: ``"pass"`` or ``"deny"``, recorded as
                ``output.decision``.
            kind: ``"human"`` (a person decided) or ``"guardrail"`` (code
                decided), recorded as ``properties.kind``.
            **properties: Further properties recorded on the gate, I-JSON
                values only (policies read them). The CrewAI agent role and
                task description are added under ``crewai`` when known.

        Raises:
            KyvvuConfigError: If no governed kickoff is running in the
                caller's context, or its task is no longer open.
            ValueError: If *kind* or *decision* is not one of the values
                above (the ``Kyvvu`` client's gate validation, ``kv.add_step``).
            HookAborted: If a policy blocks the gate step itself. The native
                CrewAI veto carries the policy error as its cause.
        """
        run = self._run_in_caller(flush=True)
        if run is None or not self.task_is_open(run.task_id):
            raise KyvvuConfigError(
                "listener.gate() was called outside a governed CrewAI kickoff; call it "
                "from a task guardrail, callback or tool while listener.kickoff() runs"
            )
        gate_properties: Dict[str, Any] = {"kind": kind, **properties}
        metadata = {
            key: str(value) for key, value in (
                ("agent_role", run.agent_role), ("task_description", run.task_description),
            ) if value
        }
        if metadata:
            gate_properties.setdefault("crewai", metadata)
        try:
            mapped = self.template.match({"event": "native_gate", "name": name})
            if mapped is None:
                raise KyvvuConfigError("The behavior template must map native_gate")
            self.kv.add_step(
                mapped["kind"], mapped.get("step_name", name),
                properties={**mapped.get("properties", {}), **gate_properties},
                output={"decision": decision},
                task_id=run.task_id,
            )
        except KyvvuBlockedError as exc:
            self.on_block(run.task_id, exc)
            self._abort_call(run.task_id, exc)
            raise self._abort(exc) from exc

    def approval(self, call: Any, question: str, *, name: str = "human_approval") -> None:
        """Ask through a CrewAI call hook and record the human's gate decision.

        Install the calling before-tool or before-model hook before constructing
        this listener, so approval finishes before the governed action is
        evaluated. Only the literal answer ``approve`` passes; empty input and
        other feedback deny and raise CrewAI's ``HookAborted``. While CrewAI
        waits for input, the gate remains a pending intent, never a pass.
        """
        run = self._run_for_hook(call)

        token = self.kv.push_task_context(run.task_id)
        try:
            intended = self.kv.start_gate(name)
            answer = call.request_human_input(
                prompt=question, default_message="Type 'approve' to continue; any other answer denies:",
            )
            if answer != "approve":
                self.kv.finish_gate(intended, False)
                raise GateDenied("Human approval denied")
            # Keep the context alive until consumption: a later call must not
            # inherit an approval by reusing a released object's Python id.
            run.approvals[id(call)] = (call, intended)
        except Exception as exc:
            if isinstance(exc, KyvvuBlockedError):
                self.on_block(run.task_id, exc)
            self._abort_call(run.task_id, exc)
            raise self._abort(exc) from exc
        finally:
            self.kv.pop_task_context(token)

    def _record_approval(self, run: _CrewRun, call: Any, run_id: str) -> None:
        """Consume this call's approval immediately before evaluating the call."""
        approval = run.approvals.pop(id(call), None)
        if approval is not None:
            _, intended = approval
            self.complete_approval(intended, True, task_id=run.task_id, call_run_id=run_id)

    def _finish_run(self, run: _CrewRun) -> None:
        with self._run_lock:
            run_id = self._task_runs.pop(run.task_id, None)
            if run_id:
                self._runs.pop(run_id, None)
                for event_id, mapped_run in list(self._event_runs.items()):
                    if mapped_run == run_id:
                        self._event_runs.pop(event_id, None)
            if not self._runs:
                self._event_parents.clear()
            if self._crew_task_id == run.task_id:
                self._crew_task_id = None
            if run.scope:
                run.scope.finished.set()

    def setup_listeners(self, crewai_event_bus: Any) -> None:
        """Register all event handlers on the CrewAI event bus.

        Called by ``BaseEventListener.__init__`` during construction.

        Args:
            crewai_event_bus: The CrewAI global event bus instance.
        """
        # -- Task lifecycle ------------------------------------------------

        @crewai_event_bus.on(CrewKickoffStartedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_crew_kickoff_started(source: Any, event: Any) -> None:
            crew_name = getattr(event, "crew_name", "crew")
            context: Dict[str, Any] = {
                "event": "crew_kickoff_started",
                "name": str(crew_name),
            }
            try:
                tid = self.emit_task_start(context)
            except KyvvuBlockedError as exc:
                scope = self._scope.get()
                if scope:
                    scope.blocked_exception = exc
                    scope.finished.set()
                raise
            run_id = str(getattr(event, "event_id", None) or uuid.uuid4())
            run = _CrewRun(tid, scope=self._scope.get())
            with self._run_lock:
                self._runs[run_id] = run
                self._event_runs[run_id] = run_id
                self._task_runs[tid] = run_id
                self._last_run = run_id
                self._crew_task_id = tid
                self._blocked = False
                self._blocked_error = None
                self._blocked_exception = None
            self._current_run.set(run_id)

            scope = self._scope.get()
            if not (scope and scope.governed) and any(
                _rule_result_on_message(policy.rule_type, policy.params) is not True
                for policy in self.kv.runner._engine._store.get_applicable(
                    "step_execution", self.kv.agent_id
                )
            ):
                # CrewAI's event bus cannot stop a direct crew.kickoff() from
                # delivering the answer after a final-message block.
                logger.warning(
                    "CrewAI's event bus cannot stop direct crew.kickoff() from "
                    "delivering a blocked final answer; use listener.kickoff(crew, inputs=...) "
                    "to withhold it"
                )

            # Emit user input message (step.message GET)
            inputs = getattr(event, "inputs", None)
            msg_context: Dict[str, Any] = {
                "event": "on_message_in",
                    "name": "user_input",
                "task_id": tid,
            }
            msg_input: Dict[str, Any] = {}
            if inputs:
                msg_input["inputs"] = inputs if isinstance(inputs, dict) else str(inputs)
            msg_run_id = str(uuid.uuid4())
            self.emit_step(msg_context, input_data=msg_input, step_run_id=msg_run_id)
            self.record_step(msg_run_id, output={"status": "received"})

        @crewai_event_bus.on(CrewKickoffCompletedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_crew_kickoff_completed(source: Any, event: Any) -> None:
            crew_name = getattr(event, "crew_name", "crew")
            run = self._run_for_event(event, warn=True)
            if run is None:
                return
            task_id = run.task_id
            if run.blocked:
                # A boundary/message block in an event handler has no hook
                # to close it; call hooks close their task immediately.
                blocked_context: Dict[str, Any] = {
                    "event": "crew_kickoff_failed",
                    "name": str(crew_name),
                }
                blocked_error = Exception(str(run.blocked_exception))
                self._record_unfinished(task_id, str(blocked_error))
                self.safe_end_task(
                    task_id,
                    lambda: self.emit_task_error(
                        blocked_context, blocked_error, task_id=task_id
                    ),
                )
                self._finish_run(run)
                return
            self._record_unfinished(task_id, "call did not complete before crew finished")

            if run.scope is not None and run.scope.governed:
                run.scope.completed_run = run
                run.scope.crew_name = str(crew_name)
                run.scope.finished.set()
                return

            if not self.task_is_open(task_id):
                if self._was_evicted(task_id):
                    logger.warning("kyvvu: the crew's output was not checked: task %s has expired", task_id)
                self.owned_tasks.discard(task_id)
                self._finish_run(run)
                return

            # Emit crew output message (step.message POST)
            output = getattr(event, "output", None) or getattr(event, "result", None)
            msg_context: Dict[str, Any] = {
                "event": "on_message_out",
                    "name": "crew_output",
                "task_id": task_id,
            }
            msg_output: Dict[str, Any] = {"status": "success"}
            msg_input: Dict[str, Any] = {}
            if output is not None:
                response = str(output)[:2000]
                msg_input["outputs"] = response
                msg_output["result"] = response
            msg_run_id = str(uuid.uuid4())
            try:
                self.emit_step(
                    msg_context, input_data=msg_input, step_run_id=msg_run_id,
                )
            except KyvvuBlockedError as exc:
                # CrewAI's event bus can swallow callback exceptions. Close the
                # task here and retain the block for the kickoff caller's scope.
                blocked_error = exc
                blocked_context = {
                    "event": "crew_kickoff_failed",
                    "name": str(crew_name),
                }
                self.safe_end_task(
                    task_id,
                    lambda: self.emit_task_error(blocked_context, blocked_error, task_id=task_id),
                )
                self._finish_run(run)
                raise
            self.record_step(msg_run_id, output=msg_output)

            context: Dict[str, Any] = {
                "event": "crew_kickoff_completed",
                "name": str(crew_name),
            }
            self.safe_end_task(
                task_id,
                lambda: self.emit_task_end(context, task_id=task_id),
            )
            if self._was_evicted(task_id):
                logger.warning("kyvvu: task %s expired before the crew finished; its output was delivered", task_id)
            self._finish_run(run)

        @crewai_event_bus.on(CrewKickoffFailedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_crew_kickoff_failed(source: Any, event: Any) -> None:
            crew_name = getattr(event, "crew_name", "crew")
            error = getattr(event, "error", None) or Exception("crew failed")
            if not isinstance(error, Exception):
                error = Exception(str(error))
            context: Dict[str, Any] = {
                "event": "crew_kickoff_failed",
                "name": str(crew_name),
            }
            run = self._run_for_event(event, warn=True)
            if run is None:
                return
            task_id = run.task_id
            self._record_unfinished(task_id, str(error))
            self.safe_end_task(
                task_id,
                lambda: self.emit_task_error(
                    context, error, task_id=task_id
                ),
            )
            self._finish_run(run)

        # -- Agent metadata ------------------------------------------------

        @crewai_event_bus.on(AgentExecutionStartedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_agent_started(source: Any, event: Any) -> None:
            agent = getattr(event, "agent", None)
            run = self._run_for_event(event)
            if run:
                run.agent_role = getattr(agent, "role", None) if agent else None

        @crewai_event_bus.on(AgentExecutionCompletedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_agent_completed(source: Any, event: Any) -> None:
            run = self._run_for_event(event)
            if run:
                run.agent_role = None

        @crewai_event_bus.on(AgentExecutionErrorEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_agent_error(source: Any, event: Any) -> None:
            run = self._run_for_event(event)
            if run:
                run.agent_role = None

        # -- CrewAI Task metadata ------------------------------------------

        @crewai_event_bus.on(TaskStartedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_task_started(source: Any, event: Any) -> None:
            task = getattr(event, "task", None)
            run = self._run_for_event(event)
            if run:
                run.task_description = getattr(task, "description", None) if task else None

        @crewai_event_bus.on(TaskCompletedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_task_completed(source: Any, event: Any) -> None:
            run = self._run_for_event(event)
            if run:
                run.task_description = None

        @crewai_event_bus.on(TaskFailedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_task_failed(source: Any, event: Any) -> None:
            run = self._run_for_event(event)
            if run:
                run.task_description = None

        # Failure events can complete a pending step when CrewAI does not run
        # an after-call hook. They never make a policy decision.

        # A crew agent runs its executor as an internal Flow, and CrewAI makes
        # that Flow's FlowStartedEvent the parent of the agent's tool and model
        # events, so it is part of the ancestry those events resolve through.

        @crewai_event_bus.on(FlowStartedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_flow_started(source: Any, event: Any) -> None:
            self._run_for_event(event)

        @crewai_event_bus.on(ToolUsageStartedEvent)  # type: ignore[untyped-decorator]
        def on_tool_started(source: Any, event: Any) -> None:
            self._run_for_event(event)

        @crewai_event_bus.on(LLMCallStartedEvent)  # type: ignore[untyped-decorator]
        def on_llm_started(source: Any, event: Any) -> None:
            self._run_for_event(event)

        @crewai_event_bus.on(LLMCallFailedEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_llm_failed(source: Any, event: Any) -> None:
            runs = self._llm_hook_runs.get()
            if runs:
                error = getattr(event, "error", "LLM call failed")
                self.record_step(runs[-1], output={"status": "failed", "error": str(error)})

        @crewai_event_bus.on(ToolUsageErrorEvent)  # type: ignore[untyped-decorator]  # untyped crewai
        def on_tool_error(source: Any, event: Any) -> None:
            runs = self._tool_hook_runs.get()
            if runs:
                error = getattr(event, "error", "Tool call failed")
                self.record_step(runs[-1][0], output={"status": "failed", "error": str(error)})

    def _record_unfinished(self, task_id: str, error: str) -> None:
        for run_id, step in list(self.pending_steps.items()):
            if step.task_id == task_id:
                self.record_step(run_id, output={"status": "failed", "error": error})

    def _hook_context(self, event: str, name: str, task_id: str, call: Any) -> Dict[str, Any]:
        context: Dict[str, Any] = {
            "event": event, "name": name, "task_id": task_id,
        }
        agent = getattr(call, "agent", None)
        task = getattr(call, "task", None)
        metadata: Dict[str, str] = {}
        with self._run_lock:
            run_id = self._task_runs.get(task_id)
            run = self._runs.get(run_id) if run_id else None
        role = getattr(agent, "role", None) or (run.agent_role if run else None)
        description = getattr(task, "description", None) or (run.task_description if run else None)
        if role:
            metadata["agent_role"] = str(role)
        if description:
            metadata["task_description"] = str(description)
        if metadata:
            context["crewai_metadata"] = metadata
        return context

    def _abort_call(self, task_id: str, error: Exception) -> None:
        if isinstance(error, KyvvuBlockedError):
            self._retain_block(task_id, error)
        with self._run_lock:
            run_id = self._task_runs.get(task_id)
            run = self._runs.get(run_id) if run_id else None
            if run:
                run.abort_exception = error
            if self._crew_task_id == task_id:
                self._crew_task_id = None
        self._record_unfinished(task_id, str(error))
        self.safe_end_task(task_id, lambda: self.kv.flush_task_error(task_id, error))

    def _abort(self, error: Optional[BaseException]) -> Exception:
        """Return the ``HookAborted`` that stops a CrewAI call for *error*.

        CrewAI's flow runtime logs every exception leaving an agent step at
        ERROR (``crewai.flow.runtime ERROR Error executing listener
        call_llm_and_parse: ...``) unless the exception says it has been
        logged already. A policy block has been: the engine logs the
        ``policy violation`` line and the caller receives CrewAI's
        ``HookAborted`` with the engine error as its cause. Only a block is marked, so any other
        failure behind a hook -- a step that could not be recorded, an
        unattributable call -- keeps CrewAI's ERROR line.
        """
        aborted: Exception = self._hook_aborted(str(error))
        if isinstance(error, KyvvuBlockedError):
            aborted._flow_listener_logged = True  # type: ignore[attr-defined]
        return aborted

    def _refuse_tool(self, task_id: str, name: str, error: Exception) -> Exception:
        """End the run for a refused tool call, unless it only needs an approval."""
        if _needs_only_approval(error):
            return self._hook_aborted(  # type: ignore[no-any-return]
                f"{name} was blocked because it needs an approval first. After the approval, make a new tool call."
            )
        self._abort_call(task_id, error)
        return self._abort(error)

    def _before_tool_call(self, call: Any) -> None:
        run = self._run_for_hook(call)
        if run.abort_exception is not None or run.blocked_exception is not None:
            error = run.abort_exception or run.blocked_exception
            raise self._abort(error) from error
        task_id = run.task_id
        if task_id is None:
            return
        name = str(getattr(call, "tool_name", None) or "tool")
        run_id = str(uuid.uuid4())
        context = self._hook_context("tool_usage_started", name, task_id, call)
        tool_input = getattr(call, "tool_input", None)
        input_data = {
            "tool_args": tool_input if isinstance(tool_input, dict) else str(tool_input)
        } if tool_input else {}
        active = tuple(entry for entry in self._tool_hook_runs.get() if entry[0] in self.pending_steps)
        self.enter_tool(name, run_id)
        try:
            with self._run_lock:
                self._record_approval(run, call, run_id)
                self.emit_step(context, input_data=input_data, step_run_id=run_id)
                from ._dispatch import watch

                watch(self, run_id, call)
        except Exception as exc:
            self.exit_tool(run_id)
            refusal = self._refuse_tool(task_id, name, exc)
            # CrewAI calls the after hook for a refused call too.
            self._tool_hook_runs.set(active + ((run_id, str(refusal) if _needs_only_approval(exc) else ""),))
            raise refusal from exc
        token = self.kv.push_task_context(task_id)
        self._tool_hook_runs.set(active + ((run_id, token),))

    def _after_tool_call(self, call: Any) -> Optional[str]:
        """Record the result, or tell the model that its call needs an approval."""
        runs = self._tool_hook_runs.get()
        if runs:
            run_id, token = runs[-1]
            self._tool_hook_runs.set(runs[:-1])
            if isinstance(token, str):
                return token or None
            self.exit_tool(run_id)
            from ._dispatch import release

            release(run_id)
            try:
                error = getattr(call, "error", None)
                if error is None and str(getattr(call, "tool_result", "")).startswith("Error executing tool: "):
                    error = call.tool_result
                output: Dict[str, Any] = {"status": "failed" if error else "success"}
                if error:
                    output["error"] = str(error)
                elif getattr(call, "tool_result", None) is not None:
                    output["result"] = str(call.tool_result)[:2000]
                self.record_step(run_id, output=output)
            finally:
                self.kv.pop_task_context(token)
        return None

    def _before_llm_call(self, call: Any) -> None:
        run = self._run_for_hook(call)
        if run.abort_exception is not None or run.blocked_exception is not None:
            error = run.abort_exception or run.blocked_exception
            raise self._abort(error) from error
        task_id = run.task_id
        if task_id is None:
            return
        model = getattr(call, "llm", None)
        model_name = getattr(model, "model", None)
        name = str(model_name or (model if isinstance(model, str) else "llm"))
        run_id = str(uuid.uuid4())
        context = self._hook_context("llm_call_started", name, task_id, call)
        messages = getattr(call, "messages", None)
        input_data = {"messages": str(messages)} if messages else {}
        try:
            with self._run_lock:
                self._record_approval(run, call, run_id)
                self.emit_step(context, input_data=input_data, step_run_id=run_id)
        except Exception as exc:
            self._abort_call(task_id, exc)
            raise self._abort(exc) from exc
        active = tuple(run for run in self._llm_hook_runs.get() if run in self.pending_steps)
        self._llm_hook_runs.set(active + (run_id,))

    def _after_llm_call(self, call: Any) -> None:
        runs = self._llm_hook_runs.get()
        if runs:
            run_id = runs[-1]
            self._llm_hook_runs.set(runs[:-1])
            error = getattr(call, "error", None)
            output: Dict[str, Any] = {"status": "failed" if error else "success"}
            if error:
                output["error"] = str(error)
            elif getattr(call, "response", None) is not None:
                output["result"] = str(call.response)[:2000]
            self.record_step(run_id, output=output)

    # ------------------------------------------------------------------
    # Metadata enrichment
    # ------------------------------------------------------------------

    @property
    def is_blocked(self) -> bool:
        """Whether a policy has blocked this listener.

        A tool call that only needs an approval does not count, because the
        crew can continue after it.

        Tool and model blocks abort through synchronous hooks. A block from a
        task or message event can still be swallowed by CrewAI's event bus;
        check this property after ``crew.kickoff()`` to detect those blocks::

            listener = KyvvuCrewAIListener(kv)
            result = crew.kickoff()
            if listener.is_blocked:
                print(f"Blocked: {listener.blocked_reason}")
                # Handle the block — e.g. discard the result, alert, etc.

        Returns:
            ``True`` if such a block happened during this task.
        """
        scope = self._scope.get()
        return scope.blocked_exception is not None if scope else self._blocked

    @property
    def blocked_reason(self) -> Optional[str]:
        """The error message from the policy that blocked execution, or ``None``."""
        scope = self._scope.get()
        if scope:
            return str(scope.blocked_exception) if scope.blocked_exception else None
        return self._blocked_error

    @property
    def blocked_exception(self) -> Optional[KyvvuBlockedError]:
        """The :class:`KyvvuBlockedError` that blocked this task, or ``None``.

        A caller can re-raise this after ``kickoff()`` to surface a block
        swallowed by a task or message event handler::

            result = crew.kickoff()
            if listener.blocked_exception is not None:
                raise listener.blocked_exception
        """
        scope = self._scope.get()
        return scope.blocked_exception if scope else self._blocked_exception

    def build_properties(
        self,
        matched: Dict[str, Any],
        context: Dict[str, Any],
        step_run_id: str,
    ) -> Dict[str, Any]:
        """Inject ``properties.crewai`` metadata BEFORE policy evaluation.

        Overrides the base hook so CrewAI agent/task metadata (carried on the
        event context) is visible to policy rules at evaluation time.
        """
        properties: Dict[str, Any] = dict(matched.get("properties", {}))
        crewai_meta = context.get("crewai_metadata")
        if crewai_meta:
            properties["crewai"] = crewai_meta
        return properties

    def emit_step(
        self, context: Dict[str, Any], input_data: Optional[Dict[str, Any]],
        step_run_id: str, *, evaluate: bool = True,
    ) -> None:
        """Retain every block except that of a tool call, for which :meth:`on_block` decides."""
        try:
            super().emit_step(context, input_data, step_run_id, evaluate=evaluate)
        except KyvvuBlockedError as exc:
            if context["event"] != "tool_usage_started":
                self._retain_block(context["task_id"], exc)
            raise

    def on_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Retain a block unless the step only needs an approval."""
        if not _needs_only_approval(exc):
            self._retain_block(task_id, exc)

    def _retain_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Retain the original policy block for callers and later hooks."""
        with self._run_lock:
            run_id = self._task_runs.get(task_id)
            run = self._runs.get(run_id) if run_id else None
            if run:
                run.blocked_exception = exc
                if run.scope:
                    run.scope.blocked_exception = exc
            if run_id == self._last_run:
                self._blocked = True
                self._blocked_error = str(exc)
                self._blocked_exception = exc
