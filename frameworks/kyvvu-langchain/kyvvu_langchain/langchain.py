# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""LangChain callback integration for Kyvvu.

Maps LangChain / LangGraph callback events to the v0.05 atomic behavior
vocabulary via :class:`FrameworkAdapter`.  Each callback method is a thin
adapter that builds a context dict and delegates to the base class.

Typical usage::

    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    kv = Kyvvu(api_url="http://...", api_key="KvKey-...", agent_key="bot")
    kv.register_agent(name="Math Agent")

    handler = KyvvuLangChainHandler(kv)
    chain = LLMChain(llm=llm, prompt=prompt, callbacks=[handler])
    result = chain.run("Solve 2+2")

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from dataclasses import dataclass
from threading import RLock
from typing import Any, ClassVar, Dict, List, Mapping, Optional, Sequence
from uuid import UUID, uuid4

from kyvvu import (
    ActionKind, FrameworkAdapter, Kyvvu, KyvvuBlockedError, KyvvuConfigError,
    default_template,
)
from kyvvu_engine import MAX_COLLECTION_ITEMS, Behavior, EvalResult, harness_decision, to_ijson_capture
from pydantic import ValidationError

try:
    from langchain_core.agents import AgentFinish
    from langchain_core.callbacks import BaseCallbackHandler
    from langchain_core.outputs import LLMResult
    from langchain_core.runnables.config import var_child_runnable_config
    from langchain_core.tools import BaseTool
except ImportError as exc:
    raise ImportError(
        "langchain-core is required for KyvvuLangChainHandler. "
        "Install with: pip install kyvvu-langchain"
    ) from exc

from ._tools import TOOL_KINDS, body_defaults, own_declaration, without_injected

logger: logging.Logger = logging.getLogger(__name__)

__all__ = ["KyvvuLangChainHandler"]


class _PolicyBlockFilter(logging.Filter):
    """LangChain logs every callback exception before propagating it.

    Expected policy blocks already have engine trace evidence, and a pause
    for an answer is not an error. Keep all unrelated callback warnings,
    including faults in Kyvvu callbacks.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        raised = sys.exception()
        return not (
            record.msg == "Error in %s.%s callback: %s"
            # A pause for an answer is LangGraph's interrupt, raised from the callback that asks.
            and (isinstance(raised, KyvvuBlockedError) or _is_interrupt(raised))
        )


logging.getLogger("langchain_core.callbacks.manager").addFilter(_PolicyBlockFilter())


NEW_TASK_WARNING = (
    "This run continues an earlier run in a new task. Policies that look at earlier steps do not "
    "see the steps from before the pause. Use interrupt() or KyvvuMiddleware to keep them."
)


def _is_interrupt(error: Optional[BaseException]) -> bool:
    """Whether *error* is LangGraph's ``GraphInterrupt`` or a subclass of it, such as ``NodeInterrupt``."""
    return any(base.__name__ == "GraphInterrupt" for base in type(error).__mro__)


def _thread_id(metadata: Any) -> Optional[str]:
    """Return the checkpointer thread that LangGraph copies into a run's metadata, if any."""
    value = metadata.get("thread_id") if isinstance(metadata, dict) else None
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value) else None


def _can_pause() -> bool:
    """Whether the run that this callback belongs to has a checkpointer, which a pause needs."""
    try:
        from langgraph.constants import CONFIG_KEY_CHECKPOINTER
    except ImportError:
        return False
    config = var_child_runnable_config.get() or {}
    return bool(config.get("configurable", {}).get(CONFIG_KEY_CHECKPOINTER))


def needs_only_approval(blocked: KyvvuBlockedError | EvalResult) -> bool:
    """Whether a passed gate is all that the blocked step is missing."""
    result = blocked.result if isinstance(blocked, KyvvuBlockedError) else blocked
    return harness_decision(result.action, result.policies, can_show_warning=True) == "ask"


@dataclass
class _ApprovalAnswer:
    """One answer, shared only with descendants of its execution context."""

    task_id: str
    intended: Optional[Behavior]
    name: str
    approved: bool
    consumed: bool = False


class KyvvuLangChainHandler(FrameworkAdapter, BaseCallbackHandler):
    """LangChain callback handler for Kyvvu compliance monitoring.

    Pure adapter: accepts an already-constructed :class:`~kyvvu.core.Kyvvu`
    instance and binds LangChain's callback stream to it via
    :class:`FrameworkAdapter`.

    ``raise_error = True`` causes LangChain to propagate exceptions raised
    inside callback methods (required for ``KyvvuBlockedError`` to abort
    the chain).

    Args:
        kyvvu: A configured :class:`~kyvvu.core.Kyvvu` instance.
        template: A :class:`BehaviorTemplate` (replaces the built-in and governs
            both steps and task boundaries), or the default
            :data:`kyvvu.default_template`. ``None`` is refused.

    Example::

        kv = Kyvvu(api_url="...", api_key="KvKey-...", agent_key="bot")
        kv.register_agent(name="Math Agent")
        handler = KyvvuLangChainHandler(kv)
        agent.invoke({"input": "2+2"}, config={"callbacks": [handler]})
    """

    template_name: str = "langchain"
    template_package: str = "kyvvu_langchain.templates"
    example_package: str = "kyvvu_langchain"
    raise_error: bool = True
    # Async tool callbacks must share the task context with the tool body.
    run_inline: bool = True

    #: The boundaries this handler opens. The template must match each of
    #: them, checked at construction.
    boundary_contexts: ClassVar[Mapping[ActionKind, Sequence[Dict[str, Any]]]] = {
        ActionKind.task_start: ({"event": "on_chain_start"},),
        ActionKind.task_end: ({"event": "on_chain_end"},),
        ActionKind.task_error: ({"event": "on_chain_error"},),
    }

    #: Every ``event`` value this handler puts in a template context, and so
    #: the only events a template rule for this handler can ever match. The
    #: single source: each context is built through :meth:`_event`, which
    #: refuses an event missing from this set, and a contract test refuses a
    #: built-in template rule that names one outside it. ``on_agent_finish``
    #: is deliberately absent: the root ``on_chain_end`` closes the task.
    emitted_events: ClassVar[frozenset[str]] = frozenset({
        "on_chain_start", "on_chain_end", "on_chain_error",
        "on_message_in", "on_message_out",
        "on_llm_start", "on_chat_model_start", "on_retriever_start",
        "on_tool_start", "on_custom_event",
    })

    def __init__(
        self,
        kyvvu: "Kyvvu",
        template: object = default_template,
        *,
        on_block: str = "error",
    ) -> None:
        """Bind LangChain callbacks to the client and behavior template.

        Args:
            kyvvu: The client.
            template: The behavior template.
            on_block: ``"error"`` raises every block. ``"ask"`` first asks a person, for a tool
                call that is only missing a passed gate: the run pauses with LangGraph's
                ``interrupt()``, and resumes with
                ``Command(resume=approval_answer(item.value, approved))``. The answer is recorded
                as the human gate of the call, and the policies then decide. This needs a
                checkpointer and a ``thread_id``.
        """
        if on_block not in ("error", "ask"):
            raise KyvvuConfigError(f'{type(self).__name__} on_block must be "error" or "ask", not {on_block!r}')
        FrameworkAdapter.__init__(self, kyvvu, template)
        BaseCallbackHandler.__init__(self)
        self.on_block_mode = on_block
        # Whether a person rejected the tool call that this context is checking.
        self._rejected: ContextVar[bool] = ContextVar(f"kyvvu_rejected_{id(self)}", default=False)
        from ._dispatch import install

        install()
        # Chain nesting depth tracker — only top-level chains open tasks.
        self._chain_depth: Dict[str, int] = {}
        # Permission lives only in this execution context until the next call.
        self._answered_approval: ContextVar[Optional[_ApprovalAnswer]] = ContextVar(
            f"kyvvu_approval_{id(self)}", default=None,
        )
        # Gate completion and call preflight form one history transition.
        self._step_lock = RLock()
        from ._approval import ensure_positions

        ensure_positions()
        self._blocks: dict[str, KyvvuBlockedError] = {}
        self._last_block: Optional[KyvvuBlockedError] = None
        # The checkpointer thread of each running root run, and the tasks whose run is pausing.
        self._threads: dict[str, str] = {}
        self._pausing: set[str] = set()
        # Dedupe set for per-conflict override warnings: (tool_name, dotted_path).
        self._warned_conflicts: set[tuple[Optional[str], str]] = set()

    def approval(
        self, question: str, *, name: str = "approval",
        requested_call: Optional[Dict[str, Any]] = None, approves: Optional[str] = None,
    ) -> bool:
        """Ask through LangChain's LangGraph interrupt/resume runtime.

        Call inside a checkpointed agent node before its protected operation.
        The first call interrupts without granting approval. Resume with
        ``Command(resume=approval_answer(item.value, approved))``, importing
        ``approval_answer`` from ``kyvvu_langchain``. Only an answer echoing
        this request's token with a boolean decision queues a human gate for
        the next captured action. Changed names, questions or call fingerprints
        raise ValueError before approval. Supply JSON-compatible
        ``requested_call`` (tool name and arguments) to bind its fingerprint.
        Use bind: action and gate_kind: human for per-call policy scope.
        Pass the ID of the call as ``approves`` to put it on the waiting gate.
        Install ``kyvvu-langchain[approval]`` for this runtime.
        """
        from importlib import import_module

        try:
            runtime = import_module("langgraph.types")
        except ImportError as exc:
            raise ImportError("Native approval requires kyvvu-langchain[approval]") from exc
        from ._approval import approval_request, validate_answer, occurrence_id

        # A new request supersedes any unused answer in this node execution,
        # including when the caller recovers a refused answer.
        self._answered_approval.set(None)
        payload = approval_request(name, question, requested_call, occurrence_id())
        try:
            resume_value = runtime.interrupt(payload)
        except import_module("langgraph.errors").GraphInterrupt:
            with self._step_lock:
                # A question that is asked again, because another one was answered, keeps its gate.
                # The client holds the waiting gate, so that a new handler finds it when the answer arrives.
                if self.kv.waiting_gate(payload["kyvvu_approval"]) is None:
                    self._start_approval_gate(name, approves, payload["kyvvu_approval"])
            raise
        answer = validate_answer(resume_value, payload)
        task_id = self.kv.current_task_id
        if task_id is None:
            raise RuntimeError("Native approval requires an active task")
        # Replayed answers authorise only this execution's next captured call.
        # Defer new intents until that call, so unused replayed answers cannot
        # leave pending steps in a per-call gate history window.
        intended = self.kv.waiting_gate(payload["kyvvu_approval"], task_id)
        self._answered_approval.set(_ApprovalAnswer(task_id, intended, name, answer))
        return answer

    def _start_approval_gate(
        self, name: str, approves: Optional[str] = None, request: Optional[str] = None,
    ) -> Behavior:
        """Record an intent, retaining a policy block even if the host recovers."""
        try:
            return self.kv.start_gate(
                name, properties={"approves": approves} if approves else None, request=request,
            )
        except KyvvuBlockedError as exc:
            task_id = self.kv.current_task_id
            if task_id is not None:
                self.on_block(task_id, exc)
            raise

    @property
    def is_blocked(self) -> bool:
        """Whether a block that this handler saw has failed the last root task."""
        return self._last_block is not None

    @property
    def blocked_exception(self) -> Optional[KyvvuBlockedError]:
        """The block that :attr:`is_blocked` reports, even when the host recovered it."""
        return self._last_block

    def on_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Retain the first hard block until this task's terminal callback."""
        if not needs_only_approval(exc):
            self._retain_block(task_id, exc)

    def _retain_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Fail the task with its first retained block, even if the host recovers it."""
        self._last_block = self._blocks.setdefault(task_id, exc)

    def close_after_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Release per-task failure and approval state when a callback closes it."""
        self._last_block = exc
        self._blocks.pop(task_id, None)
        self._answered_approval.set(None)
        super().close_after_block(task_id, exc)

    def emit_step(
        self, context: Dict[str, Any], input_data: Optional[Dict[str, Any]],
        step_run_id: str, *, evaluate: bool = True,
    ) -> None:
        """Place an answered approval immediately before its next host action."""
        with self._step_lock:
            task_id = str(context.get("task_id", ""))
            approval = self._answered_approval.get()
            context = dict(context)
            context["call_id"] = context.get("call_id") or str(step_run_id)
            if approval is not None and approval.task_id == task_id and not approval.consumed:
                approval.consumed = True
                self._answered_approval.set(None)
                try:
                    self.complete_approval(
                        approval.intended or self._start_approval_gate(approval.name), approval.approved,
                        task_id=task_id, call_run_id=step_run_id, call_id=context["call_id"],
                    )
                except KyvvuBlockedError as exc:
                    self.on_block(task_id, exc)
                    raise
            super().emit_step(context, input_data, step_run_id, evaluate=evaluate)

    def _untraced_parent(self, run_id: str) -> Optional[str]:
        """Return *run_id*, or the running LangChain run if *run_id* is LangSmith's current run inside its task."""
        from langsmith.run_helpers import get_tracing_context

        trace = get_tracing_context()
        tree = trace["parent"]
        # LangSmith drops the run when its trace ends, but keeps the id.
        if str(tree.id if tree else trace.get("distributed_parent_id")) != run_id:
            return run_id
        order = tree.dotted_order if tree else run_id
        # A request header can set the trace, so LangChain's id decides the task and the trace only confirms it.
        config = var_child_runnable_config.get() or {}
        running = str(getattr(config.get("callbacks"), "parent_run_id", None))
        task_runs = self.runs_by_root.get(self.root_run_ids.get(running, ""), set())
        return running if any(part[-36:] in task_runs for part in order.split(".")) else None

    def opens_task(self, parent_run_id: Optional[UUID]) -> bool:
        """Whether a chain with this parent is the first run of a new task.

        With LangSmith tracing on, LangChain passes the run of a ``@traceable`` function as the
        parent of a chain that has no LangChain parent. That chain opens a task, as it does with
        tracing off. A run that a trace header set does not count, nor a trace that names a run
        of an open task.
        """
        if parent_run_id is None:
            return True
        from langsmith.run_helpers import get_tracing_context

        trace = get_tracing_context()
        tree = trace["parent"]
        if tree is None or tree.id != parent_run_id or tree.id == trace.get("distributed_parent_id"):
            return False
        # LangChain's own run decides; the trace only explains where the parent came from.
        config = var_child_runnable_config.get() or {}
        if getattr(config.get("callbacks"), "parent_run_id", None) is not None:
            return False
        return not any(part[-36:] in self.root_run_ids for part in tree.dotted_order.split("."))

    def resolve_root(
        self, run_id: str, parent_run_id: Optional[str], *, opening_root: bool = False
    ) -> str:
        """Resolve the root task from LangChain's own parent run."""
        if not opening_root:
            ancestor = parent_run_id if parent_run_id is not None else run_id
            running = self._untraced_parent(ancestor)
            if running is None or (parent_run_id is None and running != run_id):
                raise KyvvuConfigError(
                    f"Cannot resolve callback run {run_id!r} to an open task: "
                    f"only its LangSmith trace names {ancestor!r}. "
                    f"In a new thread, run the call in a copy of the agent's context"
                )
            parent_run_id = running
        return super().resolve_root(run_id, parent_run_id, opening_root=opening_root)

    def _start_run(self, run_id: str, parent_run_id: Optional[str], *, opening_root: bool = False) -> str:
        """Resolve the root task of a new run, whose id the caller may have chosen."""
        with self._step_lock:
            # A resumed task keeps the id of its first run.
            known = run_id if run_id in self.runs_by_root else self.root_run_ids.get(run_id)
            parent = self._untraced_parent(parent_run_id) if parent_run_id else None
            if known is not None and (parent is None or known != self.root_run_ids.get(parent)):
                raise KyvvuConfigError(f"LangChain run {run_id!r} already belongs to another call; use a new run_id")
            return self.resolve_root(run_id, parent_run_id, opening_root=opening_root)

    # ------------------------------------------------------------------
    # Property enrichment — forward framework tags + tool self-declaration
    # ------------------------------------------------------------------

    #: Internal LangChain/LangGraph tag prefixes filtered out of forwarded tags.
    _INTERNAL_TAG_PREFIXES = ("seq:", "graph:", "langsmith:")
    _MODEL_PARAM_KEYS = frozenset({
        "temperature", "max_tokens", "max_output_tokens", "top_p", "top_k",
        "frequency_penalty", "presence_penalty", "seed", "n", "stop", "logprobs",
    })

    @classmethod
    def _event(cls, event: str) -> str:
        """Return ``event`` after checking that it is in :attr:`emitted_events`.

        Raises:
            ValueError: If the handler would emit an event it does not declare.
        """
        if event not in cls.emitted_events:
            raise ValueError(
                f"{cls.__name__} emits {event!r}, which is not in its "
                f"emitted_events; declare it there"
            )
        return event

    @classmethod
    def _context(
        cls, event: str, name: str, task_id: str, *, metadata: Any = None,
        tags: Any = None, **fields: Any,
    ) -> Dict[str, Any]:
        return {
            "event": cls._event(event), "name": name, "task_id": task_id,
            "metadata": metadata, "tags": tags, **fields,
        }

    def build_properties(
        self,
        matched: Dict[str, Any],
        context: Dict[str, Any],
        step_run_id: str,
    ) -> Dict[str, Any]:
        """Enrich template properties with framework tags and tool metadata.

        Run metadata overlays template properties and framework tags at leaves.
        A model's invoked name and framework provider remain authoritative.

        Args:
            matched: The template-matched behavior field dict.
            context: The original event context for this step (carries the
                LangChain ``metadata`` and ``tags`` forwarded by the callback).
            step_run_id: The pairing run identifier for this step.

        Returns:
            Properties dict to attach to the emitted Behavior.
        """
        props = dict(matched.get("properties", {}))

        if matched.get("kind") == "step.model":
            serialized = context.get("serialized")
            if isinstance(serialized, dict):
                kwargs = serialized.get("kwargs")
                if isinstance(kwargs, dict):
                    model_params = {
                        key: value for key, value in kwargs.items()
                        if key in self._MODEL_PARAM_KEYS and value is not None
                    }
                    if model_params:
                        props["model_params"] = model_params
            metadata = context.get("metadata")
            if isinstance(metadata, dict):
                provider = metadata.get("ls_provider")
                if isinstance(provider, str) and provider:
                    props["provider"] = provider

        # Framework tags — drop internal LangChain/LangGraph bookkeeping tags.
        tags = context.get("tags")
        if isinstance(tags, (list, tuple)):
            filtered = [
                t
                for t in tags
                if not (
                    isinstance(t, str)
                    and t.startswith(self._INTERNAL_TAG_PREFIXES)
                )
            ]
            if filtered:
                props["tags"] = filtered

        # Run self-declaration overlays template attributes at each leaf.
        meta = context.get("metadata")
        if isinstance(meta, dict) and isinstance(meta.get("kyvvu"), dict):
            declared = dict(meta["kyvvu"])
            if context.get("event") == "on_tool_start":
                # A tool's verb and kind are fields of the step; the template reads the tool's own.
                stated = context.get("declared") or {}
                for key in ("verb", "kind"):
                    if key in declared and declared.pop(key) != stated.get(key):
                        self._warn_ignored_declaration(context.get("name"), key)
            # Model identity comes from the invocation and the framework.
            if matched.get("kind") == "step.model":
                protected = {
                    key: declared.pop(key) for key in ("model", "provider")
                    if key in declared
                }
                self._warn_property_conflicts(
                    context.get("name"), props, protected, ignored=True
                )
            self._warn_property_conflicts(context.get("name"), props, declared)
            props = self.kv.merge_properties(props, declared)

        return props

    def _warn_ignored_declaration(self, tool_name: Optional[str], key: str) -> None:
        """Log once per tool that a verb or kind from the run config or a trace header is not used."""
        if (tool_name, f"run.{key}") in self._warned_conflicts:
            return
        self._warned_conflicts.add((tool_name, f"run.{key}"))
        logger.warning(
            "kyvvu: the run of tool %r has %r in metadata['kyvvu'], which the tool does not state itself; "
            "ignored. Only the tool's own metadata sets its verb and kind.", tool_name, key,
        )

    def _warn_property_conflicts(
        self,
        tool_name: Optional[str],
        base: Dict[str, Any],
        overlay: Dict[str, Any],
        _path: str = "",
        *,
        ignored: bool = False,
    ) -> None:
        """Log a deduped runtime warning for each attempted override.

        Walks *overlay* against *base*. Where their values differ at the
        same dotted path, a warning is emitted once per
        ``(tool_name, dotted_path)`` (tracked in :attr:`_warned_conflicts`).
        Dict/dict pairs recurse. Keys present only in *overlay* add new
        properties and are not treated as conflicts.

        Args:
            tool_name: Name of the run declaring the conflicting metadata.
            base: The current (template-derived) properties dict.
            overlay: The run's ``metadata["kyvvu"]`` overlay.
            _path: Internal accumulator for the dotted property path.
            ignored: Whether the conflicting self-declaration is discarded.
        """
        for key, over_val in overlay.items():
            if key not in base:
                continue
            base_val = base[key]
            path = f"{_path}.{key}" if _path else key
            if isinstance(base_val, dict) and isinstance(over_val, dict):
                self._warn_property_conflicts(
                    tool_name, base_val, over_val, path, ignored=ignored
                )
                continue
            if base_val == over_val:
                continue
            dedupe_key = (tool_name, path)
            if dedupe_key in self._warned_conflicts:
                continue
            self._warned_conflicts.add(dedupe_key)
            logger.warning(
                "kyvvu: run %r overrides template property %s (%r -> %r); %s",
                tool_name, path, base_val, over_val,
                "ignored" if ignored else "applied",
            )

    # ------------------------------------------------------------------
    # Chain callbacks — task lifecycle
    # ------------------------------------------------------------------

    def _note_pause(self, error: BaseException, run_id: UUID, parent_run_id: Optional[UUID]) -> None:
        """Remember that the task of *run_id* pauses, when LangGraph's interrupt ends a child of the root run.

        An interrupt deeper down does not count. A graph with its own checkpointer that a tool
        starts pauses by itself: its ``invoke()`` returns and the root run goes on to its answer.
        """
        if _is_interrupt(error) and self._chain_depth.get(str(parent_run_id)) == 0:
            task_id = self.root_run_ids.get(str(run_id))
            if task_id is not None:
                self._pausing.add(task_id)

    def _continue_paused(self, run_id: str, inputs: Any, thread: str) -> bool:
        """Continue the task that paused on *thread*, if this run resumes it.

        A run resumes with ``Command(resume=...)``, or with ``None`` as its input. Any other input
        is a new question: the paused task is closed and the run opens a task of its own.

        Raises:
            KyvvuConfigError: If the run resumes with ``Command(resume=...)`` and its task is gone.
        """
        answers = getattr(inputs, "resume", None) is not None
        paused = self.kv.take_paused_task(thread)
        if not answers and inputs is not None:
            if paused is not None:
                self.owned_tasks.add(paused)
                context: Dict[str, Any] = {"event": self._event("on_chain_end"), "name": "chain", "outputs": {}}
                self.safe_end_task(paused, lambda: self.emit_task_end(context, task_id=paused))
            return False
        if paused is None:
            if answers:
                raise KyvvuConfigError(
                    f"The task of the paused run on thread {thread!r} is gone, so the run cannot continue. "
                    f"Resume in the same process, with the same Kyvvu client, before the task expires."
                )
            logger.warning(NEW_TASK_WARNING)
            return False
        self.owned_tasks.add(paused)
        with self._step_lock:
            self.forget_root(run_id)
            self.root_run_ids[run_id] = paused
            self.runs_by_root.setdefault(paused, set()).add(run_id)
        self._threads[run_id] = thread
        self.kv.resume_task(paused)
        return True

    def on_chain_start(
        self,
        serialized: Dict[str, Any],
        inputs: Dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Top-level chain start opens a task; sub-chains are tracked for depth.

        Raises:
            KyvvuBlockedError: If the task.start is blocked by policy.
        """
        is_top = self.opens_task(parent_run_id)
        depth = 0 if is_top else (self._chain_depth.get(str(parent_run_id), 0) + 1)
        # Register root for nested callback resolution
        self._start_run(
            str(run_id),
            None if is_top else str(parent_run_id),
            opening_root=is_top,
        )
        self._chain_depth[str(run_id)] = depth

        if not is_top:
            if getattr(inputs, "resume", None) is not None:
                # Only a top-level run continues a paused task: this resumed graph runs inside another runnable.
                logger.warning(NEW_TASK_WARNING)
            return

        from ._approval import reset_positions

        reset_positions()
        self._last_block = None
        self._answered_approval.set(None)
        thread = _thread_id(kwargs.get("metadata"))
        if thread is not None:
            try:
                continued = self._continue_paused(str(run_id), inputs, thread)
            except Exception:
                self._chain_depth.pop(str(run_id), None)
                self.forget_root(str(run_id))
                raise
            if continued:
                return
            self._threads[str(run_id)] = thread
        serialized = serialized or {}
        step_name = (
            serialized.get("name")
            or (serialized.get("id") or ["chain"])[-1]
        )
        context: Dict[str, Any] = {
            "event": self._event("on_chain_start"),
            "name": str(step_name),
            "serialized": serialized,
            "inputs": inputs,
        }
        try:
            task_id = self.emit_task_start(context, task_id=str(run_id))
        except Exception:
            # Nothing was opened: forget the run so its end callback, if the
            # framework still sends one, finds nothing to close.
            self._threads.pop(str(run_id), None)
            self._chain_depth.pop(str(run_id), None)
            self.forget_root(str(run_id))
            raise

        # Emit step.message GET — record user input as first behavior
        msg_run_id = f"{run_id}__message_in"
        msg_context: Dict[str, Any] = {
            "event": self._event("on_message_in"),
            "name": "user_input",
            "task_id": task_id,
        }
        try:
            self.emit_step(msg_context, input_data={"inputs": inputs}, step_run_id=msg_run_id)
            self.record_step(msg_run_id, output={"status": "success"})
        except KyvvuBlockedError as exc:
            # Raised out of on_chain_start, so LangChain never starts the run
            # and never calls on_chain_error: close the task here.
            self._threads.pop(str(run_id), None)
            self._chain_depth.pop(str(run_id), None)
            self.close_after_block(task_id, exc)
            raise

    def on_chain_end(
        self,
        outputs: Dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Top-level chain end closes the task."""
        is_top = self._chain_depth.pop(str(run_id), 0) == 0

        if not is_top:
            return

        root_task_id = self.root_run_ids.get(str(run_id), str(run_id))
        thread = self._threads.pop(str(run_id), None)
        pausing = root_task_id in self._pausing
        self._pausing.discard(root_task_id)
        block = self._blocks.get(root_task_id)
        if block is not None:
            self.close_after_block(root_task_id, block)
            raise block

        if pausing and thread is not None and self.task_is_open(root_task_id):
            # The run waits for an answer: a later run on this thread continues the task.
            self._answered_approval.set(None)
            self.forget_root(root_task_id)
            self.kv.clear_active_tools()
            self.kv.pause_task(thread, root_task_id)
            return

        ours = root_task_id in self.owned_tasks
        # The root chain end is the single outbound response path.
        if root_task_id not in self.ended_tasks and self.task_is_open(root_task_id):
            msg_run_id = f"{run_id}__message_out"
            msg_context: Dict[str, Any] = {
                "event": self._event("on_message_out"),
                    "name": "agent_response",
                "task_id": root_task_id,
            }
            try:
                self.emit_step(msg_context, input_data={"outputs": outputs}, step_run_id=msg_run_id)
                self.record_step(msg_run_id, output={"status": "success"})
            except KyvvuBlockedError as exc:
                # The root has finished, so on_chain_error will not follow.
                self.close_after_block(root_task_id, exc)
                raise

        context: Dict[str, Any] = {
            "event": self._event("on_chain_end"),
            "name": kwargs.get("name", "chain"),
            "outputs": outputs,
        }
        self.safe_end_task(root_task_id, lambda: self.emit_task_end(context, task_id=root_task_id))
        if ours and self._was_evicted(root_task_id):
            raise KyvvuConfigError(f"task {root_task_id!r} expired before the run finished, so its answer is withheld")

    def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Top-level chain error emits task.error and flushes."""
        is_top = self._chain_depth.pop(str(run_id), 0) == 0

        if not is_top:
            self._note_pause(error, run_id, parent_run_id)
            return

        root_task_id = self.root_run_ids.get(str(run_id), str(run_id))
        self._threads.pop(str(run_id), None)
        self._pausing.discard(root_task_id)
        self._answered_approval.set(None)
        exc = self._blocks.pop(root_task_id, None) or (
            error if isinstance(error, Exception) else Exception(str(error))
        )
        if isinstance(exc, KyvvuBlockedError):
            self._last_block = exc
        context: Dict[str, Any] = {"event": self._event("on_chain_error"), "name": "chain"}
        self.safe_end_task(root_task_id, lambda: self.emit_task_error(context, exc, task_id=root_task_id))

    # ------------------------------------------------------------------
    # LLM callbacks — step.model
    # ------------------------------------------------------------------

    def on_llm_start(
        self,
        serialized: Dict[str, Any],
        prompts: List[str],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Evaluate step.model before LLM execution.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this LLM call.
        """
        self._on_model_start("on_llm_start", serialized, prompts, run_id, parent_run_id, **kwargs)

    def _on_model_start(
        self, event: str, serialized: Dict[str, Any], prompts: List[str],
        run_id: UUID, parent_run_id: Optional[UUID], **kwargs: Any,
    ) -> None:
        root_task_id = self._start_run(
            str(run_id),
            str(parent_run_id) if parent_run_id else None,
        )
        serialized = serialized or {}
        kw = serialized.get("kwargs", {})
        model_name = (
            kw.get("model_name")
            or kw.get("model")
            or kwargs.get("invocation_params", {}).get("model_name")
            or serialized.get("name")
            or "llm"
        )
        context = self._context(
            event, str(model_name), root_task_id,
            serialized=serialized, metadata=kwargs.get("metadata"), tags=kwargs.get("tags"),
        )
        self.emit_step(
            context,
            input_data={"prompts": prompts[:MAX_COLLECTION_ITEMS]},
            step_run_id=str(run_id),
        )

    def on_chat_model_start(
        self,
        serialized: Dict[str, Any],
        messages: List[List[Any]],
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Evaluate step.model before chat model execution.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this model call.
        """
        flat_prompts = [str(msg) for batch in messages for msg in batch]
        self._on_model_start(
            event="on_chat_model_start",
            serialized=serialized,
            prompts=flat_prompts,
            run_id=run_id,
            parent_run_id=parent_run_id,
            **kwargs,
        )

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record completed step.model."""
        output_text: Optional[str] = None
        if response.generations:
            gen = response.generations[0]
            if gen:
                first = gen[0]
                output_text = getattr(first, "text", None) or str(first)
        self.record_step(str(run_id), output={"status": "success", "result": output_text})

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record failed step.model."""
        exc = error if isinstance(error, Exception) else Exception(str(error))
        self.record_step(str(run_id), output={
            "status": "failed",
            "error": str(exc),
            "error_type": type(exc).__name__,
        })

    # ------------------------------------------------------------------
    # Retriever callbacks — step.resource GET
    # ------------------------------------------------------------------

    def on_retriever_start(
        self,
        serialized: Dict[str, Any],
        query: str,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Evaluate step.resource GET before retriever execution.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this retrieval.
        """
        root_task_id = self._start_run(
            str(run_id),
            str(parent_run_id) if parent_run_id else None,
        )
        serialized = serialized or {}
        retriever_name = serialized.get("name") or "retriever"
        context = self._context(
            "on_retriever_start", str(retriever_name), root_task_id,
            serialized=serialized, metadata=kwargs.get("metadata"), tags=kwargs.get("tags"),
        )
        self.emit_step(context, input_data={"query": query}, step_run_id=str(run_id))

    def on_retriever_end(
        self,
        documents: Any,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record completed retriever step."""
        doc_count = len(documents) if hasattr(documents, "__len__") else None
        self.record_step(str(run_id), output={
            "status": "success",
            "result": {"documents_retrieved": doc_count},
        })

    def on_retriever_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record failed retriever step."""
        exc = error if isinstance(error, Exception) else Exception(str(error))
        self.record_step(str(run_id), output={
            "status": "failed",
            "error": str(exc),
            "error_type": type(exc).__name__,
        })

    # ------------------------------------------------------------------
    # Tool callbacks — step.resource
    # ------------------------------------------------------------------

    def on_tool_start(
        self,
        serialized: Dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Evaluate step.resource before tool execution.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this tool call.
        """
        root_task_id = self._start_run(
            str(run_id),
            str(parent_run_id) if parent_run_id else None,
        )
        serialized = serialized or {}
        tool_name = serialized.get("name") or "tool"
        declared = own_declaration(str(tool_name), kwargs.get("metadata"))
        inputs = kwargs.get("inputs")
        context = self._context(
            "on_tool_start", str(tool_name), root_task_id,
            serialized=serialized, metadata=kwargs.get("metadata"), tags=kwargs.get("tags"),
            call_id=kwargs.get("tool_call_id"), declared=declared,
            # The template reads the arguments by name. A tool called with one text has no names.
            input=to_ijson_capture(inputs) if isinstance(inputs, dict) else input_str,
        )
        self.enter_tool(str(tool_name), str(run_id))
        rejected = self._rejected.set(False)
        try:
            try:
                input_data = self.tool_input(input_str, inputs)
                if self.on_block_mode == "ask":
                    self._ask_first(context, input_data, str(run_id), inputs)
                self.emit_step(context, input_data=input_data, step_run_id=str(run_id))
            except KyvvuBlockedError as exc:
                if self._rejected.get():
                    setattr(exc, "rejected_by_person", True)
                elif self.on_block_mode == "ask" and needs_only_approval(exc) and not _can_pause():
                    exc.args = (f'{exc}. on_block="ask" needs a checkpointer to ask a person: build the agent or '
                                f"graph with one, and pass a thread_id when you invoke it.",)
                raise
            except ValidationError as exc:
                if not declared:
                    raise
                # A stated kind with the verb of the tool's name, such as step.message for delete_note.
                verbs = ", ".join(TOOL_KINDS[declared.get("kind", "step.resource")])
                raise KyvvuConfigError(
                    f"Tool {tool_name!r} states {declared} in metadata['kyvvu'], and the verb of its name does not "
                    f"go with that kind. State a verb too: {verbs}."
                ) from exc
            from ._dispatch import watch

            watch(self, str(run_id))
        except BaseException:
            # The tool will not run, so it is not "current".
            self.exit_tool(str(run_id))
            raise
        finally:
            self._rejected.reset(rejected)

    def _ask_first(
        self, context: Dict[str, Any], input_data: Dict[str, Any], step_run_id: str, arguments: Any,
    ) -> None:
        """Pause for a person's answer when a passed gate is all that this tool call is missing.

        The step is the one that :meth:`emit_step` evaluates next. The answer permits nothing by
        itself: it is recorded as a gate, and the policies then decide about the call.
        """
        call_id = str(context.get("call_id") or step_run_id)
        intended = self.build_step({**context, "call_id": call_id}, input_data, step_run_id)
        task_id = intended.task_id
        if not needs_only_approval(self.kv.peek_step(intended, self.kv.make_eval_context(intended.agent_id, task_id))):
            return
        if not _can_pause():
            return
        name = str(context["name"])
        shown = arguments if arguments is not None else context.get("input")
        token = self.kv.push_task_context(task_id)
        try:
            approved = self.approval(
                f"Approve the call {name}({shown})?", name=name, approves=call_id,
                requested_call={"name": name, "args": json.loads(json.dumps(shown, default=str))},
            )
        finally:
            self.kv.pop_task_context(token)
        self._rejected.set(not approved)

    def tool_input(self, input_str: str, inputs: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Return the step input for a tool callback's arguments, as text by default."""
        return {"input": input_str}

    def final_input(
        self, tool: BaseTool, positional: tuple[Any, ...], named: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return the step input for the arguments of a tool body, as text by default.

        The text includes the default values that only the body has.
        """
        defaults = without_injected(tool, body_defaults(tool, positional, named))
        if not positional:
            return {"input": str(defaults | named)}
        if defaults:
            return {"input": str((*positional, defaults))}
        return {"input": str(positional[0] if len(positional) == 1 else positional)}

    def final_arguments(self, tool: BaseTool, positional: tuple[Any, ...], named: Dict[str, Any]) -> Any:
        """Return the validated arguments of a tool body as the template reads them, without injected ones."""
        if positional:
            return positional[0] if len(positional) == 1 else list(positional)
        return tool._filter_injected_args(named)

    def on_tool_end(
        self,
        output: str,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record completed tool step."""
        self.exit_tool(str(run_id))
        self.record_step(str(run_id), output={"status": "success", "result": output})

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Record failed tool step."""
        self._note_pause(error, run_id, parent_run_id)
        self.exit_tool(str(run_id))
        exc = error if isinstance(error, Exception) else Exception(str(error))
        self.record_step(str(run_id), output={
            "status": "failed",
            "error": str(exc),
            "error_type": type(exc).__name__,
        })

    # ------------------------------------------------------------------
    # Agent callbacks
    # ------------------------------------------------------------------

    def on_agent_finish(
        self,
        finish: AgentFinish,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        **kwargs: Any,
    ) -> None:
        """Leave response evaluation and task closure to the root chain end."""

    # ------------------------------------------------------------------
    # Custom event callback
    # ------------------------------------------------------------------

    def on_custom_event(
        self,
        name: str,
        data: Any,
        *,
        run_id: UUID,
        parent_run_id: Optional[UUID] = None,
        tags: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Handle application-defined custom events (``adispatch_custom_event``).

        Maps to the template ``on_custom_event`` rule. Default behavior is
        ``step.unknown`` unless the template overrides by name pattern.

        Args:
            name: Event name chosen by the application.
            data: Arbitrary event payload.
            run_id: LangChain run identifier.
            parent_run_id: Parent run identifier.
            tags: Optional tags from the run context.
            metadata: Optional metadata from the run context.
            **kwargs: Additional callback fields supplied by LangChain.
        """
        root_task_id = self.resolve_root(
            str(run_id),
            str(parent_run_id) if parent_run_id else None,
        )
        context = self._context(
            "on_custom_event", str(name), root_task_id,
            data=data, metadata=metadata, tags=tags,
        )
        # One runnable may dispatch the same event name any number of times,
        # and the name is unbounded: neither may reach the action_id, which
        # must be unique within the task and fit the API's 255 characters.
        # The name is the step_name (from the template).
        step_run_id = f"{run_id}__custom_{uuid4().hex}"
        self.emit_step(context, input_data={"data": data}, step_run_id=step_run_id)
        self.record_step(step_run_id, output={"status": "success"})
