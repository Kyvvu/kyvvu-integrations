# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Shared base class for framework integrations.

:class:`FrameworkAdapter` provides the common machinery that every
framework integration (LangChain, CrewAI, ...) needs:

- Template matching via :meth:`match`
- Task lifecycle emission via :meth:`emit_task_start`, :meth:`emit_task_end`,
  :meth:`emit_task_error`
- Two-phase step emission via :meth:`emit_step` / :meth:`record_step`
  (an event the template has no rule for is recorded as ``step.unknown``)
- Task ownership: an adapter opens, and closes, only its own task
- Per-step property injection hook via :meth:`build_properties`
- Block hook (circuit breaker) via :meth:`on_block`
- Nested callback resolution via :meth:`resolve_root`
- Idempotent flush guard via :meth:`end_task_once`
- Crash-safe lifecycle flush via :meth:`safe_end_task`

Subclasses set :attr:`template_name` and :attr:`template_package`, then implement framework-specific
callback methods that build context dicts and delegate to the base.

No framework-specific imports are made in this module.

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import logging
import time
from uuid import uuid4
from importlib import resources
from typing import Any, Callable, ClassVar, Dict, Mapping, Optional, Sequence

from kyvvu import (
    ActionKind, Behavior, BehaviorTemplate, Kyvvu,
    KyvvuBlockedError, KyvvuConfigError, PolicyLoadError, TaskStateError, Verb,
    default_template,
)
from kyvvu_engine import capture_dict, capture_step_name, compliant_action_id, compliant_task_id, to_ijson_capture

logger: logging.Logger = logging.getLogger(__name__)

__all__ = ["FrameworkAdapter"]


#: The task boundaries a custom template must cover: the four of AAG 1.0,
#: frozen here on purpose. A template written for 1.0 covers exactly these;
#: checking it against the engine's live ``TASK_BOUNDARY_KINDS`` instead would
#: make every 1.0 custom template fail construction the day a later engine adds
#: a boundary kind. Code that opens a newer boundary checks it itself.
COVERED_BOUNDARY_KINDS: frozenset[ActionKind] = frozenset({
    ActionKind("task.start"),
    ActionKind("task.end"),
    ActionKind("task.error"),
    ActionKind("task.idle"),
})


class FrameworkAdapter:
    """Base class for framework integrations.

    Subclasses set :attr:`template_name` to the name of their YAML template
    (e.g. ``"langchain"``) and :attr:`template_package` to the importable
    package containing it. :attr:`example_package` is the package whose
    ``manifests/example.yaml`` applies when there is no API key and no manifest.

    Args:
        kyvvu_instance: An already-constructed :class:`~kyvvu.core.Kyvvu`
            instance. The adapter does not own identity acquisition -- the
            caller is responsible for configuring and (optionally) registering
            the ``Kyvvu`` instance before constructing the adapter.
        template: A pre-loaded :class:`BehaviorTemplate`, which **replaces**
            the packaged template for this integration, or the default
            :data:`kyvvu.default_template` (the resource named by
            :attr:`template_name` in :attr:`template_package`, or the file named by
            ``KV_TEMPLATE_LOCATION`` if that is set). ``None`` is refused with
            :class:`~kyvvu.exceptions.KyvvuConfigError`: a callback integration
            cannot build behaviors without a template. The one template
            governs both this adapter's steps **and** the task boundaries it
            opens. It is validated at construction against
            :attr:`boundary_contexts`.

    Example subclass::

        class MyFrameworkHandler(FrameworkAdapter):
            template_name = "myframework"

            def on_event(self, event_data):
                ctx = {"event": "on_event", "name": event_data.name}
                self.emit_task_start(ctx)
    """

    #: Subclasses override these with the name and package of their template.
    template_name: str = "decorator"
    template_package: str = "kyvvu.templates"
    #: The import package that ships this integration's ``manifests/example.yaml``.
    example_package: str = "kyvvu"

    #: The task-boundary events this adapter opens, per ``kind``: each
    #: value is the event contexts the adapter passes to the template when it
    #: emits that boundary. The template is checked against them at
    #: construction. The default probes by ``kind`` alone, which is how
    #: the decorator template is written.
    boundary_contexts: ClassVar[Mapping[ActionKind, Sequence[Dict[str, Any]]]] = {
        kind: ({},) for kind in COVERED_BOUNDARY_KINDS
    }

    def __init__(
        self,
        kyvvu_instance: Kyvvu,
        template: object = default_template,
    ) -> None:
        self.kv: Kyvvu = kyvvu_instance
        self.template: BehaviorTemplate = _resolve_adapter_template(
            template, self.template_name, self.template_package,
            kyvvu_instance._settings.template_location,
        )
        _check_boundary_coverage(
            self.template, self.boundary_contexts, type(self).__name__
        )

        kyvvu_instance._use_example(self.example_package)

        # Per-run state — all instance-level, no class-level mutable state.
        self.pending_steps: Dict[str, Behavior] = {}
        self.start_times: Dict[str, float] = {}
        # The event of each tool call that is not recorded yet.
        self._tool_contexts: Dict[str, Dict[str, Any]] = {}
        self.root_run_ids: Dict[str, str] = {}
        self.runs_by_root: Dict[str, set[str]] = {}
        self.ended_tasks: set[str] = set()
        # Tasks this adapter opened. It closes only these: a task that
        # someone else opened is refused at start, and one that user code has
        # already ended is not ended a second time.
        self.owned_tasks: set[str] = set()
        # Events already reported as unmatched, so the warning is once each.
        self.warned_unmatched: set[str] = set()

    # ------------------------------------------------------------------
    # Template matching
    # ------------------------------------------------------------------

    def match(self, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Match an event context to behavior fields via the template.

        Args:
            context: Framework-specific event context dict.

        Returns:
            Behavior field dict, or ``None`` when no rule matches. The caller
            decides what a miss means: :meth:`emit_step` records it as
            ``step.unknown`` rather than dropping it.
        """
        # BehaviorTemplate comes from kyvvu_templates. Annotate the result
        # explicitly so match() stays well-typed here whatever mypy can see
        # of that package.
        result: Optional[Dict[str, Any]] = self.template.match(context)
        if result is None:
            event = str(context.get("event", "?"))
            if event not in self.warned_unmatched:
                self.warned_unmatched.add(event)
                logger.warning(
                    "kyvvu: template %r has no rule for event %r; recording it "
                    "as step.unknown (context: %s)",
                    self.template.name, event, context,
                )
        else:
            logger.debug("kyvvu: matched context %s -> %s", context, result)
        return result

    # ------------------------------------------------------------------
    # Task lifecycle
    # ------------------------------------------------------------------

    def emit_task_start(
        self,
        context: Dict[str, Any],
        task_id: Optional[str] = None,
        *,
        properties: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Emit a ``task.start`` Behavior and return the task_id.

        Delegates to :meth:`Kyvvu.start_task` with the matched context, and
        remembers that this adapter owns the task.

        Args:
            context: Event context for template matching.
            task_id: Explicit task_id to use (e.g. LangChain run_id).
                When ``None``, ``start_task`` generates a UUID. A
                framework-supplied id outside the ``task_id`` grammar is
                mapped by :func:`kyvvu_engine.compliant_task_id`, never
                refused, and the raw value is kept as
                ``properties.raw.task_id``; use the returned id from then on.
            properties: Properties merged on top of the template's for the
                ``task.start`` (e.g. framework correlation identifiers).

        Returns:
            The task_id assigned to this task.

        Raises:
            KyvvuBlockedError: If the task is blocked by policy.
            KyvvuConfigError: If a task is already active in this context (the
                adapter manages its own task), or the template cannot build
                the boundary.
        """
        logger.debug("kyvvu: emit task.start context=%s task_id=%s", context, task_id)
        current = self.kv.current_task_id
        if current is not None and self._client_has_open(current):
            raise KyvvuConfigError(
                f"{type(self).__name__} manages its own task, but task "
                f"{current!r} is already active in this context. Drop the "
                f"explicit kv.start_task() and let the handler open the task. "
                f"If an earlier step was blocked, the task was left open "
                f"(a block never ends a task): end it first with "
                f"kv.end_task() or kv.error_task()."
            )
        if task_id is not None and compliant_task_id(task_id) != task_id:
            raw = task_id
            task_id = compliant_task_id(raw)
            properties = self.kv.merge_properties(properties or {}, {"raw": {"task_id": raw}})
        started = self.kv.start_task(
            task_id=task_id, context=context, properties=properties,
            _template=self.template, _framework=self.template_name,
        )
        self.owned_tasks.add(started)
        # A new task starts with no tool running, whatever an earlier one left.
        self.kv.clear_active_tools()
        return started

    def emit_task_end(
        self,
        context: Dict[str, Any],
        task_id: Optional[str] = None,
    ) -> None:
        """Emit a ``task.end`` Behavior and flush the task.

        Delegates to :meth:`Kyvvu.end_task` with the matched context.

        Args:
            context: Event context for template matching.
            task_id: Explicit task_id to close. When ``None``, resolved
                from the active task on the Kyvvu instance.
        """
        logger.debug("kyvvu: emit task.end context=%s task_id=%s", context, task_id)
        self.kv.end_task(task_id=task_id, context=context, _template=self.template)

    def emit_task_error(
        self,
        context: Dict[str, Any],
        error: Exception,
        task_id: Optional[str] = None,
    ) -> None:
        """Emit a ``task.error`` Behavior and flush the task.

        Delegates to :meth:`Kyvvu.error_task` with the matched context.

        Args:
            context: Event context for template matching.
            error: The exception that caused the task failure.
            task_id: Explicit task_id to close.
        """
        logger.debug("kyvvu: emit task.error context=%s error=%s task_id=%s", context, error, task_id)
        self.kv.error_task(
            task_id=task_id, error=error, context=context, _template=self.template
        )

    # ------------------------------------------------------------------
    # Two-phase step emission
    # ------------------------------------------------------------------

    def build_properties(
        self,
        matched: Dict[str, Any],
        context: Dict[str, Any],
        step_run_id: str,
    ) -> Dict[str, Any]:
        """Build the step properties dict from the matched template fields.

        Hook for subclasses to inject framework-specific metadata into the
        properties *before* policy evaluation (e.g. LangGraph node name,
        CrewAI agent/task metadata). The base implementation returns the
        template-matched properties unchanged (as a fresh dict).

        Args:
            matched: The template-matched behavior field dict.
            context: The original event context for this step.
            step_run_id: The pairing run identifier for this step.

        Returns:
            Properties dict to attach to the emitted Behavior.
        """
        return dict(matched.get("properties", {}))

    def tool_is_declared(self, name: str, declarations: frozenset[str]) -> bool:
        """Compare a callback name with client declarations."""
        return name in declarations

    def complete_approval(
        self, intended: Behavior, approved: bool, *, task_id: str, call_run_id: str, call_id: Optional[str] = None,
    ) -> None:
        """Settle a native approval immediately before its identified host call.

        Checkpoint resumption can open a new task. In that case the old intent
        has already been abandoned, and the answer becomes a gate in the new
        task. Otherwise settle the original intent, so it cannot hide the gate
        from a history-window policy as a second, still-pending step.
        """
        properties = {"kind": "human", "approved_run_id": call_run_id, "approves": call_id or call_run_id,
                      "call_id": intended.properties.get("call_id") or intended.action_id or str(uuid4())}
        output = {"decision": "pass" if approved else "deny"}
        if intended.task_id == task_id:
            self.kv.finish_gate(intended.model_copy(update={"properties": properties}), approved)
        else:
            self.kv.add_step(
                intended.kind, intended.step_name, task_id=task_id,
                properties=properties, output=output,
            )

    def on_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Handle a blocked step after its recording, leaving its task open.

        Subclasses (e.g. CrewAI) override to trip a circuit breaker. The base
        implementation is a no-op.

        Args:
            task_id: The task the blocked step belongs to.
            exc: The block exception.
        """
        return None

    def emit_step(
        self,
        context: Dict[str, Any],
        input_data: Optional[Dict[str, Any]],
        step_run_id: str,
        *,
        evaluate: bool = True,
    ) -> None:
        """Evaluate a pre-execution step and store the pending Behavior.

        The pending Behavior is keyed by *step_run_id* and completed
        later by :meth:`record_step`. Framework-specific property injection
        is delegated to :meth:`build_properties`; circuit-breaker behavior
        on block is delegated to :meth:`on_block`. This single implementation
        is shared by every adapter — subclasses override only the hooks.

        Args:
            context: Event context for template matching.
            input_data: Captured input key-value pairs.
            step_run_id: Run identifier used to pair with
                :meth:`record_step`; it becomes the step's ``action_id``.
                **Must be unique within the task**: reuse it only for the
                completion of this same step. A duplicate is refused: the
                engine raises ``ValueError``, which propagates and records
                nothing.
            evaluate: Whether to run policy evaluation. ``False`` is for an
                event path that can only record, such as direct CrewAI kickoff.

        An event the template has no rule for is recorded as ``step.unknown``
        (named after the event's ``name``), not dropped. This is the same
        outcome as the catch-all rule the shipped templates end with, so a
        custom template behaves like them. The decorator differs: an unmatched
        decorated call is built from the decorator's own arguments.

        A blocked step is recorded by the engine, not here.

        Raises:
            KyvvuBlockedError: If the policy engine blocks this step.
            KyvvuConfigError: If ``context["task_id"]`` is not a task open in
                this client.
            ValueError: If the engine refuses the step itself (an
                ``action_id`` already used in the task, a reserved ``kyvvu.``
                meta key). Nothing is recorded for it.
            TaskStateError: If the engine's runner does not have the task
                open (``TaskClosedError`` when it has ended). Nothing is
                recorded for it.
        """
        behavior = self.build_step(context, input_data, step_run_id)
        agent_id, task_id, kind = behavior.agent_id, behavior.task_id, behavior.kind
        if not evaluate:
            self.pending_steps[step_run_id] = behavior
            self.start_times[step_run_id] = time.monotonic()
            return
        eval_ctx = self.kv.make_eval_context(agent_id, task_id)
        logger.debug("kyvvu: emit step run_id=%s kind=%s", step_run_id, kind.value)
        try:
            self.kv.require_full_input(behavior)
            eval_result = (self.kv.preview_step(behavior, eval_ctx)
                           if context.get("event") in {"on_tool_start", "tool_usage_started"}
                           else self.kv.evaluate_pending_gate(behavior, eval_ctx) if kind is ActionKind.step_gate
                           else self.kv.runner.evaluate(behavior, eval_ctx))
        except KyvvuBlockedError as exc:
            # The engine has recorded the blocked step, with its evaluation:
            # recording it here too would be refused as a duplicate.
            self.on_block(task_id, exc)

            # The task stays open: a block never ends it. The exception
            # reaches the framework, whose error callback closes the task the
            # way it does for any other failure.
            raise
        except TaskStateError:
            # The engine refused the write itself: the task is not open in
            # its runner (TaskClosedError is a subclass). Nothing was
            # evaluated; propagate.
            raise
        except PolicyLoadError as exc:
            # The policy set could not be loaded (a ValueError, but not a
            # refusal of this step): record that its evaluation failed.
            self._record_failed_evaluation(behavior, task_id, step_run_id, exc)
            raise
        except ValueError:
            # A refusal of the step itself (an action_id already used in the
            # task, a reserved meta key, an identifier outside its grammar):
            # nothing was evaluated, and recording it would put this step's
            # content under an id that belongs to another step. Propagate.
            raise
        except Exception as exc:
            self._record_failed_evaluation(behavior, task_id, step_run_id, exc)
            raise

        self.pending_steps[step_run_id] = behavior.model_copy(
            update={"action_id": eval_result.action_id}
        )
        if context.get("event") in ("on_tool_start", "tool_usage_started"):
            self._tool_contexts[step_run_id] = context
        self.start_times[step_run_id] = time.monotonic()

    def build_step(
        self, context: Dict[str, Any], input_data: Optional[Dict[str, Any]], step_run_id: str,
    ) -> Behavior:
        """Map a framework event to the Behavior that policies evaluate, and change nothing.

        :meth:`emit_step` evaluates and stores what this returns. An integration
        calls it directly to ask the policies about a step with
        :meth:`Kyvvu.peek_step` before the step is evaluated, so that the step
        it asks about and the step it records are the same.

        Raises:
            KyvvuConfigError: If ``context["task_id"]`` is not a task open in
                this client, or a tool lacks a required declaration.
        """
        matched = self.match(context)
        if matched is None:
            # A callback this adapter already treats as a step, which the
            # active template has no rule for, is recorded as step.unknown: the
            # same thing the shipped templates' catch-all rules do. Never
            # dropped, because a dropped step is a step no policy ever saw.
            matched = {
                "kind": self.template.capture(context, agent_id=self.kv.agent_id or "", task_id="unmatched").kind.value,
                "step_name": capture_step_name(context.get("name") or context.get("event") or "unknown"),
            }

        agent_id = self.kv.agent_id or ""
        task_id = context.get("task_id", "")
        # Refuse a step into a task this client does not have open (ended, or
        # never started here) rather than start a second record of it.
        self.kv.require_open_task(task_id)

        kind = (
            ActionKind(matched["kind"]) if "kind" in matched
            else self.template.capture(context, agent_id=agent_id, task_id=task_id).kind
        )
        raw_verb = matched.get("verb")
        verb: Optional[Verb] = Verb(raw_verb) if raw_verb else None

        template_properties = matched.get("properties") or {}
        # Everything below is captured from the framework: coerce to I-JSON
        # so an unrepresentable value never fails the host's callback.
        matched = BehaviorTemplate.copy_payload({
            **matched, "properties": self.build_properties(matched, context, step_run_id),
        }, input_data)
        properties = to_ijson_capture(matched.get("properties") or {})
        properties.setdefault("call_id", str(context.get("call_id") or step_run_id))
        input_data = capture_dict(matched.get("input"))

        if context.get("event") in ("on_tool_start", "tool_usage_started"):
            tool_name = str(context.get("name") or "tool")
            is_read = self.tool_is_declared(tool_name, self.kv.read_only_tools)
            is_write = self.tool_is_declared(tool_name, self.kv.write_tools)
            if not is_read and not is_write:
                data, trust = _data_and_trust(properties)
                if (data, trust) != _data_and_trust(template_properties) and (data or trust is not None):
                    raise KyvvuConfigError(
                        f"Tool {tool_name!r} needs a read_only_tools or write_tools declaration"
                    )
            if kind in (
                ActionKind.step_resource, ActionKind.step_message,
                ActionKind.step_self, ActionKind.step_credential,
            ):
                # A client declaration outranks the template, which decides otherwise.
                if is_read and not is_write:
                    verb = Verb.GET
                elif verb is None or (is_write and verb is Verb.GET):
                    verb = Verb.POST

        behavior = Behavior(
            agent_id=agent_id,
            task_id=task_id,
            # Framework-supplied: mapped (deterministically) and normalised so
            # that an id or name outside the grammar never fails the host.
            action_id=compliant_action_id(step_run_id),
            kind=kind,
            verb=verb,
            step_name=capture_step_name(matched.get("step_name") or "", fallback=kind.value),
            properties=properties,
            input=input_data,
        )

        # Framework tool/node identities are separate from payloads. Custom
        # event names may be computed from runtime data and remain private.
        if context.get("event") in {
            "on_tool_start", "on_retriever_start", "on_llm_start", "on_chat_model_start",
            "on_message_in", "on_message_out", "tool_usage_started", "llm_call_started",
        }:
            behavior = behavior.with_trusted_step_name(capture_step_name(context.get("name")))
        return behavior

    def authorize_final_input(self, step_run_id: str, input_data: Dict[str, Any], arguments: Any = None) -> None:
        """Authorize the final input as the same action after host validation.

        Args:
            step_run_id: The run identifier of the tool call, as given to :meth:`emit_step`.
            input_data: The input to record, with the validated arguments.
            arguments: The validated arguments as the template reads them. When validation
                changed them, the template maps the call again, so that a property such as
                the file or the command is the one that the tool receives.
        """
        intended = self.pending_steps.get(step_run_id)
        if intended is None:
            return
        context = self._tool_contexts.get(step_run_id)
        arguments = to_ijson_capture(arguments)
        if context is not None and arguments is not None and arguments != context.get("input"):
            mapped = self.build_step({**context, "input": arguments}, input_data, step_run_id)
            intended = intended.model_copy(update={
                "kind": mapped.kind, "verb": mapped.verb, "properties": mapped.properties,
            })
        captured = capture_dict(input_data)
        properties = dict(intended.properties)
        if intended.input != captured:
            properties["original_input"] = intended.input
        copied = BehaviorTemplate.copy_payload({"properties": properties}, input_data)
        final = intended.model_copy(update={
            "input": capture_dict(copied.get("input")),
            "properties": to_ijson_capture(copied.get("properties") or {}),
        })
        try:
            self.kv.require_full_input(final)
            result = self.kv.runner.evaluate(final, self.kv.make_eval_context(final.agent_id, final.task_id))
        except KyvvuBlockedError as exc:
            # This call was only previewed, so its refusal settles the one action.
            self.pending_steps.pop(step_run_id, None)
            self.start_times.pop(step_run_id, None)
            self._tool_contexts.pop(step_run_id, None)
            self.kv.refuse_call_id(intended)
            self.on_block(final.task_id, exc)
            raise
        self.pending_steps[step_run_id] = final.model_copy(update={"action_id": result.action_id})

    def _record_failed_evaluation(
        self, behavior: Behavior, task_id: str, step_run_id: str, exc: BaseException,
    ) -> None:
        """Record *behavior* as a step whose evaluation failed; never raises."""
        failed_behavior = behavior.model_copy(update={"output": {
            "status": "failed", "error": _exception_text(exc),
            "error_type": type(exc).__name__,
        }})
        try:
            if self._still_open(task_id, step_run_id, "failed evaluation"):
                self.kv.runner.record(failed_behavior)
        except Exception:
            logger.exception("Failed to record evaluation failure in audit trail")

    def record_step(
        self,
        step_run_id: str,
        output: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Complete a step previously started by :meth:`emit_step`.

        Args:
            step_run_id: Run identifier used when :meth:`emit_step` was called.
            output: Step output dict (``status``, ``result`` or ``error``).
                If ``None``, a default ``{"status": "success"}`` is used.
        """
        intended = self.pending_steps.pop(step_run_id, None)
        start = self.start_times.pop(step_run_id, None)
        self._tool_contexts.pop(step_run_id, None)
        if intended is None:
            logger.debug("kyvvu: record_step called for unknown run_id=%s", step_run_id)
            return

        if not self._still_open(intended.task_id, step_run_id, "completion"):
            # The task closed while the step was in flight. Its record is
            # final; a completion now would start a second record of it.
            return

        elapsed = (time.monotonic() - start) if start is not None else 0.0
        if output is None:
            output = {"status": "success"}
            if intended.kind is ActionKind.step_gate:
                output["decision"] = "deny"
        output["execution_time_seconds"] = elapsed

        completed = intended.model_copy(update={"output": capture_dict(output)})
        try:
            self.kv.runner.record(completed)
            logger.debug("kyvvu: recorded step run_id=%s (%.3fs)", step_run_id, elapsed)
        except Exception as exc:
            logger.warning("kyvvu: record() failed for run_id=%s: %s", step_run_id, exc)

    def _still_open(self, task_id: str, step_run_id: str, what: str) -> bool:
        """True if *task_id* is still open in this client; else warn and drop.

        Re-checked at every recording boundary: a task can close between the
        check in :meth:`emit_step` and the record that follows.
        """
        if self._client_has_open(task_id):
            return True
        logger.warning(
            "kyvvu: dropping %s of run_id=%s: task %s is no longer open",
            what, step_run_id, task_id,
        )
        return False

    # ------------------------------------------------------------------
    # Nested callback resolution
    # ------------------------------------------------------------------

    def resolve_root(
        self, run_id: str, parent_run_id: Optional[str], *, opening_root: bool = False
    ) -> str:
        """Resolve the root (top-level) task_id for a nested callback.

        Frameworks like LangChain nest callbacks several layers deep.
        The mapping is retained until the root task closes, including for
        nested runs whose own end callback has already arrived. Unknown or
        closed lineage raises before a step can be evaluated.

        Args:
            run_id: The current callback's own run identifier.
            parent_run_id: Direct parent run identifier, or ``None``
                for top-level callbacks.
            opening_root: True only for the callback opening a top-level task.

        Returns:
            String task_id of the root task for this run.

        Raises:
            KyvvuConfigError: If the parent is unknown or its task is closed.
        """
        root: str | None
        if opening_root:
            if parent_run_id is not None:
                raise KyvvuConfigError("Only a top-level chain can open a root task")
            root = run_id
        else:
            ancestor = parent_run_id if parent_run_id is not None else run_id
            root = self.root_run_ids.get(ancestor)
            if root is None or not self.task_is_open(root):
                logger.warning(
                    "kyvvu: callback run_id=%s has unknown or closed parent=%s; "
                    "refusing to evaluate outside an open task",
                    run_id, ancestor,
                )
                raise KyvvuConfigError(
                    f"Cannot resolve callback run {run_id!r} to an open task "
                    f"through parent {ancestor!r}"
                )

        self.root_run_ids[run_id] = root
        self.runs_by_root.setdefault(root, set()).add(run_id)
        return root

    def forget_root(self, root: str) -> None:
        """Release every callback mapping owned by a finished root task."""
        for run_id in self.runs_by_root.pop(root, ()):
            self.root_run_ids.pop(run_id, None)

    # ------------------------------------------------------------------
    # Idempotent flush guard
    # ------------------------------------------------------------------

    def end_task_once(
        self, task_id: str, emit_fn: Callable[[], None]
    ) -> None:
        """Call *emit_fn* at most once per *task_id*.

        Guards against double-flush when multiple framework callbacks
        try to close the same task.

        Args:
            task_id: Task identifier to guard.
            emit_fn: Zero-argument callable that emits the end/error
                Behavior and flushes the task.
        """
        if task_id in self.ended_tasks:
            logger.debug("kyvvu: end_task_once skipped (already ended) task_id=%s", task_id)
            return
        if not self.task_is_open(task_id):
            # Not ours, or user code already ended it: emitting a second
            # task.end and runner.end_task would corrupt the trail.
            logger.debug("kyvvu: end_task_once skipped (not open here) task_id=%s", task_id)
            self.owned_tasks.discard(task_id)
            self.forget_root(task_id)
            return
        self.ended_tasks.add(task_id)
        self.owned_tasks.discard(task_id)
        try:
            emit_fn()
        finally:
            self.forget_root(task_id)
            # The task is closed, so no tool of this handler is still running.
            self.kv.clear_active_tools()

    # ------------------------------------------------------------------
    # Current tool (read by @kv.step, tool-call ownership)
    # ------------------------------------------------------------------

    def enter_tool(self, name: str, run_id: str) -> None:
        """Expose the tool that has just started to ``@kv.step`` in this context."""
        self.kv.enter_tool(name, run_id)

    def exit_tool(self, run_id: str) -> None:
        """Remove the tool with *run_id* (its end or error callback).

        Removes by run id, so nested tool callbacks unwind correctly and a
        callback for a tool that was never entered is a no-op.
        """
        self.kv.exit_tool(run_id)

    def task_is_open(self, task_id: str) -> bool:
        """True while *task_id* is a task this adapter opened and is still active."""
        return task_id in self.owned_tasks and self._client_has_open(task_id)

    def _client_has_open(self, task_id: str) -> bool:
        """True while *task_id* is open in the client, whoever opened it."""
        try:
            self.kv.require_open_task(task_id)
        except KyvvuConfigError:
            return False
        return True

    def _was_evicted(self, task_id: str) -> bool:
        """Whether the engine evicted *task_id*, or the client no longer remembers closing it."""
        return not self._client_has_open(task_id) and not self.kv.task_ended(task_id)

    def close_after_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Close *task_id* as an error after a block the framework cannot see.

        A block normally leaves the task open and the framework's own error
        callback closes it. That fails for a block raised **from a callback
        that is not inside a running chain**: ``on_chain_start`` (the run never
        starts, so no error callback follows) and the root's ``on_chain_end``
        (the run has already finished). Nothing else would close the task, so
        it would sit open until the sweeper evicted it. Records ``task.error``
        without re-evaluating the policy that has just decided.

        Args:
            task_id: The task the blocked step belongs to.
            exc: The block, recorded as the cause of the task error.
        """
        self.safe_end_task(task_id, lambda: self.kv.flush_task_error(task_id, exc))

    def safe_end_task(
        self, task_id: str, emit_fn: Callable[[], None]
    ) -> None:
        """End a task without propagating benign flush failures to the framework.

        Like :meth:`end_task_once` with handling for operational flush failures.

        A task-lifecycle flush (``task.end`` / ``task.error``) that fails for
        an operational reason (e.g. a transient network error in the
        exporter) must not propagate out of a framework callback — with
        ``raise_error=True`` that would crash the host chain. A
        :class:`KyvvuBlockedError` is intentionally re-raised so that an
        actual policy block on the task-completion behavior still surfaces.

        Args:
            task_id: Task identifier to guard.
            emit_fn: Zero-argument callable that emits the end/error Behavior.
        """
        try:
            self.end_task_once(task_id, emit_fn)
        except KyvvuBlockedError:
            raise
        except Exception as exc:
            if isinstance(exc, KyvvuConfigError) and self._client_has_open(task_id):
                raise
            logger.warning(
                "kyvvu: task-lifecycle flush failed for task_id=%s: %s",
                task_id, exc,
            )


def _data_and_trust(properties: Dict[str, Any]) -> tuple[Any, Any]:
    """Return ``data`` and ``target.trust``, which a tool can declare in its metadata."""
    data, target = properties.get("data"), properties.get("target")
    return data if isinstance(data, dict) else None, target.get("trust") if isinstance(target, dict) else None


def _exception_text(exc: BaseException) -> str:
    """``str(exc)`` coerced to I-JSON text; never raises."""
    try:
        text = str(exc)
    except Exception:
        text = f"<unprintable {type(exc).__name__}>"
    coerced: str = to_ijson_capture(text)
    return coerced


# ---------------------------------------------------------------------------
# Template resolution for adapters
# ---------------------------------------------------------------------------


def _load_configured(
    template_name: str, template_package: str, template_location: str | None,
) -> BehaviorTemplate:
    """Load the configured file or a template resource in its owner's package."""
    if template_location is not None:
        try:
            return BehaviorTemplate.from_path(template_location)
        except FileNotFoundError:
            raise KyvvuConfigError(
                f"KV_TEMPLATE_LOCATION points at a non-existent file: {template_location}"
            )
    resource = resources.files(template_package) / f"{template_name}.template.yaml"
    with resources.as_file(resource) as path:
        return BehaviorTemplate.from_path(path)


def _resolve_optional_template(
    explicit: object,
    template_name: str,
    template_package: str = "kyvvu.templates",
    template_location: str | None = None,
) -> Optional[BehaviorTemplate]:
    """Resolve a ``template`` argument that may legitimately be ``None``.

    * a :class:`BehaviorTemplate` is used as given (it replaces the built-in);
    * :data:`kyvvu.default_template` means ``KV_TEMPLATE_LOCATION`` if set,
      else the built-in *template_name*;
    * ``None`` means no template at all.

    Raises:
        KyvvuConfigError: If ``KV_TEMPLATE_LOCATION`` points at a missing
            file, or *explicit* is none of the three accepted kinds.
    """
    if explicit is None:
        return None
    if explicit is default_template:
        return _load_configured(template_name, template_package, template_location)
    if isinstance(explicit, BehaviorTemplate):
        return explicit
    raise KyvvuConfigError(
        f"template must be a BehaviorTemplate, kyvvu.default_template or None, "
        f"got {type(explicit).__name__}"
    )


def _resolve_adapter_template(
    explicit: object,
    template_name: str,
    template_package: str,
    template_location: str | None,
) -> BehaviorTemplate:
    """Resolve the template for a callback framework adapter.

    A given template replaces the built-in; :data:`kyvvu.default_template`
    (the default) means ``KV_TEMPLATE_LOCATION`` if set, else the named
    resource in *template_package*. There is no fall-through between them.

    Args:
        explicit: Template passed to the adapter constructor.
        template_name: Template name for this adapter (e.g. "langchain").
        template_package: Importable package containing the template resource.
        template_location: Custom template path captured in the client's settings.

    Returns:
        Resolved BehaviorTemplate.

    Raises:
        KyvvuConfigError: If *explicit* is ``None`` (a callback integration
            cannot build behaviors without a template), or
            ``KV_TEMPLATE_LOCATION`` points at a missing file.
    """
    if explicit is None:
        raise KyvvuConfigError(
            f"the {template_name!r} integration needs a template and cannot run "
            f"with template=None. Omit the argument (or pass "
            f"kyvvu.default_template) for the built-in, or pass a "
            f"BehaviorTemplate of your own."
        )
    resolved = _resolve_optional_template(
        explicit, template_name, template_package, template_location
    )
    if resolved is None:
        raise KyvvuConfigError(f"the {template_name!r} integration needs a template")
    return resolved


def _check_boundary_coverage(
    template: BehaviorTemplate,
    contexts: Mapping[ActionKind, Sequence[Dict[str, Any]]],
    owner: str,
) -> None:
    """Fail unless *template* matches every task boundary its owner opens.

    Probes with the same context shape ``Kyvvu._build_task_behavior`` builds
    (``kind`` plus the event keys), so a template passes here exactly when
    it would match at run time. There is no fall-back to the built-in: a
    template that cannot do its job is a configuration error at construction,
    not a warning mid-run.

    Args:
        template: The template to validate.
        contexts: For each boundary ``kind``, the event contexts the owner
            passes when it emits that boundary.
        owner: Name of the thing being built, for the message.

    Raises:
        KyvvuConfigError: Naming the boundary types and events with no rule.
    """
    missing: list[str] = []
    for kind in sorted(contexts, key=lambda s: s.value):
        for ctx in contexts[kind]:
            if not template.match({"kind": kind.value, **ctx}):
                event = ctx.get("event")
                missing.append(
                    f"{kind.value}" + (f" (event {event!r})" if event else "")
                )
    if missing:
        raise KyvvuConfigError(
            f"{owner}: template {template.name!r} has no rule for the task "
            f"boundaries it opens: {', '.join(missing)}. A custom template "
            f"replaces the built-in, it does not extend it, so it must cover "
            f"every boundary. Start from a copy of the "
            f"built-in template for this integration."
        )
