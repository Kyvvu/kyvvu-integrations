# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Step decorator implementation for the decorator integration.

Provides ``create_step_decorator`` -- the factory used by
:class:`~kyvvu.core.Kyvvu` to expose ``@kv.step``.

The decorator evaluates the intended step against loaded policies
**before** executing the function, then records the completed step
(including output and timing) via :class:`~kyvvu_engine.runner.KyvvuRunner`.

For the task-boundary types (``task.start``, ``task.end``, and
``task.error``), the decorator delegates entirely to the programmatic
task API on the Kyvvu instance, guaranteeing identical Behavior streams
regardless of authoring surface.

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import inspect
import logging
import time
from functools import wraps
from typing import Any, Callable, Dict, Optional, Union

from kyvvu_engine import ActionKind, Behavior, EvalContext, Verb, capture_step_name, to_ijson_capture
from kyvvu_templates import BehaviorTemplate, deep_merge
from pydantic import ValidationError

from kyvvu._task_context import _active_tools
from kyvvu.exceptions import KyvvuConfigError, KyvvuValidationError

__all__ = ["create_step_decorator"]

logger: logging.Logger = logging.getLogger(__name__)

# Step types that map to programmatic task methods.
_TASK_KINDS = {
    ActionKind.task_start,
    ActionKind.task_end,
    ActionKind.task_error,
    ActionKind.task_idle,
}


def create_step_decorator(
    kyvvu_instance: Any,
    template: Optional[BehaviorTemplate],
) -> Callable[..., Callable[..., Any]]:
    """Return a ``@step`` decorator factory bound to a Kyvvu instance.

    Not intended for direct use -- call via ``@kv.step(...)`` on a
    :class:`~kyvvu.core.Kyvvu` instance.

    Args:
        kyvvu_instance: The :class:`~kyvvu.core.Kyvvu` instance that owns
            the runner and holds agent_id / settings.
        template: The resolved :class:`BehaviorTemplate` for the decorator
            integration, or ``None`` for no template (steps are then built
            from the decorator's own arguments).

    Returns:
        A ``step(kind, verb=None, ...)`` decorator factory.
    """

    def step(
        kind: Optional[Union[str, ActionKind]] = None,
        verb: Optional[Union[str, Verb]] = None,
        *,
        step_name: Optional[str] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        capture_input: bool = True,
        capture_output: bool = True,
        **kwargs: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator that evaluates + records a step via KyvvuRunner.

        For the task-boundary types (``task.start``, ``task.end``,
        and ``task.error``), the decorator delegates entirely to the
        programmatic task API (``kv.start_task`` / ``kv.end_task`` /
        ``kv.error_task``). The decorated function body is still executed,
        but all Behavior construction and runner interaction is handled by
        the task method.

        For regular step types, the execution flow is:

        1. Build event context and call ``template.match(context)``.
        2. Deep-merge caller overrides on top of template defaults.
        3. Construct :class:`~kyvvu_engine.schemas.Behavior`.
        4. Call ``runner.evaluate()`` -- raises
           :class:`~kyvvu_engine.exceptions.KyvvuBlockedError` on block. The
           engine has already recorded the blocked step
           (``output.status == "blocked"``, with its evaluation), and the task
           is left **open**.
        5. Execute the wrapped function.
        6. Apply the template's ``output`` defaults to a successful completion,
           retaining the captured result, measured timing and actual gate
           decision. Failed calls ignore those defaults. Call
           ``runner.record()`` with the completed step -- unless the task
           closed while the function ran (it called ``kv.end_task()``, or
           another context closed it), in which case the record is dropped
           with a warning and the function's result is still returned. For a
           ``step.gate`` this is also where ``output.decision`` is
           set: ``"pass"`` on a normal return, ``"deny"`` when the function
           raises :class:`~kyvvu.exceptions.GateDenied` (re-raised) or any
           other exception (propagated unchanged). **A gate passes only when
           it returns normally**; a function that only returns "denied"
           records a pass.

        Args:
            kind: v0.05 atomic step type, e.g. ``ActionKind.step_model``
                or the string ``"step.model"``.
            verb: HTTP-style verb (``Verb.GET``, ``Verb.POST``, ...).
            step_name: Human-readable label. Defaults to ``func.__name__``.
            properties: Step-specific metadata merged on top of template
                defaults. Must be I-JSON: unlike captured arguments and return
                values, it is refused, not coerced.
            meta: Engine-reserved slot for multi-agent correlation (fields
                like ``parent_task_id``, ``parent_agent_id``). Passed through
                unchanged. Must be I-JSON, and keys starting with ``kyvvu.``
                are reserved.
            capture_input: Capture bound function arguments as ``input``.
            capture_output: Capture return value and timing as ``output``.

        Returns:
            A decorator that wraps the target callable.

        Raises:
            TypeError: At decoration time, if the decorated function is a
                generator or async generator function (not supported in 1.0).
            KyvvuValidationError: At decoration time, if ``properties`` or
                ``meta`` hold a value that is not I-JSON (names its path), or
                ``meta`` carries a reserved ``kyvvu.`` key.
            KyvvuConfigError: If no ``agent_id``, no active task, or the task
                selected in this context is not open in this client (it has
                ended, or another process started it).
            KyvvuBlockedError: If the engine blocks the step.
        """
        if "step_type" in kwargs:
            raise TypeError("step_type was renamed to kind; use kind.")
        if kwargs:
            raise TypeError(f"Unexpected step argument: {next(iter(kwargs))}")
        if kind is None:
            raise TypeError("Missing required step argument: kind")
        _kind: ActionKind = ActionKind(kind) if isinstance(kind, str) else kind
        _verb: Optional[Verb] = Verb(verb) if isinstance(verb, str) else verb
        # The caller's own properties/meta are written here, once, by the
        # developer: refuse a bad value now, by path, exactly as add_step does.
        # Only captured values (arguments, return values, template-extracted
        # properties) are coerced.
        _check_caller_payloads(properties, meta)

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            if inspect.isgeneratorfunction(func) or inspect.isasyncgenfunction(func):
                raise TypeError(
                    f"@kv.step cannot decorate {func.__name__!r}: it is a "
                    f"generator function, and generator steps are not supported "
                    f"in Kyvvu 1.0. Calling it only creates the generator, so the "
                    f"step would be recorded as a success before any of its body "
                    f"ran. Decorate the function that consumes the generator "
                    f"instead (for example one that returns list(gen()))."
                )
            if hasattr(func, "raw_function") and getattr(func, "__wrapped__", None) is func.raw_function:
                raise TypeError("Place @kv.step inside @validate_call so Kyvvu sees validated arguments")
            # Decide once at decoration time whether to use async or sync wrapper.
            if inspect.iscoroutinefunction(func):
                @wraps(func)
                async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                    agent_id: Optional[str] = kyvvu_instance.agent_id
                    if agent_id is None:
                        raise KyvvuConfigError(
                            "no agent_id \u2014 either pass agent_id to Kyvvu() "
                            "or call register_agent()"
                        )

                    if _kind in _TASK_KINDS:
                        return await _handle_task_step_async(
                            kyvvu_instance, _kind, func, args, kwargs
                        )

                    _refuse_framework_tool(func)

                    task_id: Optional[str] = kyvvu_instance.current_task_id
                    if task_id is None:
                        raise KyvvuConfigError(
                            "no active task; call kv.resume_task(task_id) "
                            "in this context"
                        )
                    # A context can still name a task that has since ended
                    # (closed from another context) -- refuse, never re-open.
                    kyvvu_instance.require_open_task(task_id)

                    intended, context, completion = _build_step(
                        kyvvu_instance, template, func, args, kwargs,
                        _kind, _verb, step_name, properties, meta,
                        capture_input, agent_id, task_id,
                    )

                    # A block raises KyvvuBlockedError and never ends the task:
                    # the engine has recorded the blocked step, and the caller
                    # chooses (error_task, end_task, or an approval gate and a
                    # retry in the same task).
                    eval_result = kyvvu_instance.evaluate_step(intended, context)
                    intended = intended.model_copy(update={"action_id": eval_result.action_id})
                    logger.debug("step %r: evaluate returned action=%s", intended.step_name, eval_result.action.value)

                    start = time.monotonic()
                    try:
                        result = await func(*args, **kwargs)
                        elapsed = time.monotonic() - start

                        output: Dict[str, Any] = {
                            "status": "success",
                            **completion,
                            "execution_time_seconds": round(elapsed, 4),
                        }
                        if capture_output:
                            output["result"] = _safe_json(result)
                        if intended.kind is ActionKind.step_gate:
                            output["decision"] = "pass"

                        # The function may have closed the task (kv.end_task()
                        # inside it), or another context may have meanwhile:
                        # a completion now would re-open it, so drop it.
                        if _task_still_open(kyvvu_instance, intended, "completion"):
                            recorded = kyvvu_instance.runner.record(
                                intended.model_copy(update={"output": output})
                            )
                            logger.debug("step %r: recorded seq=%d (%.3fs)", intended.step_name, recorded.seq, elapsed)
                        return result

                    except Exception as exc:
                        elapsed = time.monotonic() - start
                        fail_output: Dict[str, Any] = {
                            "error": _exception_text(exc), "error_type": type(exc).__name__,
                            "status": "failed", "execution_time_seconds": round(elapsed, 4),
                        }
                        if intended.kind is ActionKind.step_gate:
                            fail_output["decision"] = "deny"
                        try:
                            if _task_still_open(kyvvu_instance, intended, "failed step"):
                                kyvvu_instance.runner.record(
                                    intended.model_copy(update={"output": to_ijson_capture(fail_output)})
                                )
                        except Exception:
                            logger.exception("kyvvu: failed to record failed step")
                        raise

                return async_wrapper
            else:
                @wraps(func)
                def wrapper(*args: Any, **kwargs: Any) -> Any:
                    agent_id: Optional[str] = kyvvu_instance.agent_id
                    if agent_id is None:
                        raise KyvvuConfigError(
                            "no agent_id \u2014 either pass agent_id to Kyvvu() "
                            "or call register_agent()"
                        )

                    if _kind in _TASK_KINDS:
                        return _handle_task_step(
                            kyvvu_instance, _kind, func, args, kwargs
                        )

                    _refuse_framework_tool(func)

                    task_id: Optional[str] = kyvvu_instance.current_task_id
                    if task_id is None:
                        raise KyvvuConfigError(
                            "no active task; call kv.resume_task(task_id) "
                            "in this context"
                        )
                    # A context can still name a task that has since ended
                    # (closed from another context) -- refuse, never re-open.
                    kyvvu_instance.require_open_task(task_id)

                    intended, context, completion = _build_step(
                        kyvvu_instance, template, func, args, kwargs,
                        _kind, _verb, step_name, properties, meta,
                        capture_input, agent_id, task_id,
                    )

                    # A block raises KyvvuBlockedError and never ends the task:
                    # the engine has recorded the blocked step, and the caller
                    # chooses (error_task, end_task, or an approval gate and a
                    # retry in the same task).
                    eval_result = kyvvu_instance.evaluate_step(intended, context)
                    intended = intended.model_copy(update={"action_id": eval_result.action_id})
                    logger.debug("step %r: evaluate returned action=%s", intended.step_name, eval_result.action.value)

                    start = time.monotonic()
                    try:
                        result = func(*args, **kwargs)
                        elapsed = time.monotonic() - start

                        output: Dict[str, Any] = {
                            "status": "success",
                            **completion,
                            "execution_time_seconds": round(elapsed, 4),
                        }
                        if capture_output:
                            output["result"] = _safe_json(result)
                        if intended.kind is ActionKind.step_gate:
                            output["decision"] = "pass"

                        # The function may have closed the task (kv.end_task()
                        # inside it), or another context may have meanwhile:
                        # a completion now would re-open it, so drop it.
                        if _task_still_open(kyvvu_instance, intended, "completion"):
                            recorded = kyvvu_instance.runner.record(
                                intended.model_copy(update={"output": output})
                            )
                            logger.debug("step %r: recorded seq=%d (%.3fs)", intended.step_name, recorded.seq, elapsed)
                        return result

                    except Exception as exc:
                        elapsed = time.monotonic() - start
                        fail_output: Dict[str, Any] = {
                            "error": _exception_text(exc), "error_type": type(exc).__name__,
                            "status": "failed", "execution_time_seconds": round(elapsed, 4),
                        }
                        if intended.kind is ActionKind.step_gate:
                            fail_output["decision"] = "deny"
                        try:
                            if _task_still_open(kyvvu_instance, intended, "failed step"):
                                kyvvu_instance.runner.record(
                                    intended.model_copy(update={"output": to_ijson_capture(fail_output)})
                                )
                        except Exception:
                            logger.exception("kyvvu: failed to record failed step")
                        raise

                return wrapper

        return decorator

    return step


#: Meta keys starting with this prefix are written by Kyvvu, never by callers.
_RESERVED_META_PREFIX = "kyvvu."


def _check_caller_payloads(
    properties: Optional[Dict[str, Any]], meta: Optional[Dict[str, Any]],
) -> None:
    """Refuse caller-supplied ``properties`` / ``meta`` that ``add_step`` would refuse.

    The values are checked by the engine's own ``Behavior`` validation, so the
    rule (I-JSON, by path) is the one every other surface applies. A reserved
    ``kyvvu.`` meta key is refused too.

    Raises:
        KyvvuValidationError: Naming the path of the first value refused.
    """
    for key in meta or {}:
        if isinstance(key, str) and key.startswith(_RESERVED_META_PREFIX):
            raise KyvvuValidationError(
                f"@kv.step: meta key {key!r} is reserved: keys starting with "
                f"{_RESERVED_META_PREFIX!r} are written by Kyvvu, not by callers"
            )
    if properties is None and meta is None:
        return
    try:
        payloads: Dict[str, Any] = {}
        if properties is not None:
            payloads["properties"] = properties
        if meta is not None:
            payloads["meta"] = meta
        from kyvvu.templates import load

        load("decorator").capture(
            {"event": "payload_probe", "name": "probe"}, agent_id="", task_id="probe", **payloads,
        )
    except ValidationError as exc:
        raise KyvvuValidationError(
            "@kv.step: invalid step argument: "
            + "; ".join(
                str(err.get("msg", "")).removeprefix("Value error, ")
                if err.get("type") == "value_error"
                else f"{'.'.join(str(part) for part in err.get('loc', ()))}: {err.get('msg', '')}"
                for err in exc.errors()
            )
        ) from None


def _task_still_open(kyvvu_instance: Any, behavior: Behavior, what: str) -> bool:
    """True if *behavior*'s task is still open in this client; else warn.

    Checked again at every recording boundary, not only before the function
    runs: the decorated function itself may call ``kv.end_task()``, or another
    context may close the task while an async step is awaiting. Recording into
    a closed task would start a second record of it, so the record is dropped
    with a warning -- the same rule as
    :meth:`kyvvu.integrations.FrameworkAdapter.record_step`. Never raises, so a
    dropped record never turns the host's successful return into an error.
    """
    if behavior.task_id in kyvvu_instance.active_task_ids:
        return True
    logger.warning(
        "kyvvu: dropping %s of step %r: task %s is no longer open",
        what, behavior.step_name, behavior.task_id,
    )
    return False


def _exception_text(exc: BaseException) -> str:
    """``str(exc)`` as I-JSON text; never raises (a broken ``__str__`` included)."""
    try:
        text = str(exc)
    except Exception:
        text = f"<unprintable {type(exc).__name__}>"
    coerced: str = to_ijson_capture(text)
    return coerced


def _refuse_framework_tool(func: Callable[..., Any]) -> None:
    """Raise if *func* is the framework tool a handler is currently running.

    A handler records every tool it runs, so ``@kv.step`` on the tool itself
    would record the one call twice. Matching is by name, because the
    framework hands the handler a name, not the function.

    Raises:
        KyvvuConfigError: When the innermost running tool has *func*'s name.
    """
    running = _active_tools.get()
    if running and running[-1][0] == func.__name__:
        raise KyvvuConfigError(
            f"{func.__name__!r} is a tool the framework handler is already "
            f"running and recording, so @kv.step on it would record the call "
            f"twice. Remove the @kv.step from the tool (or exclude the tool "
            f"from the handler). Decorate only functions the framework cannot "
            f"see, such as a helper the tool calls. If this is a different "
            f"function that happens to share the tool's name, rename the helper."
        )


def _build_step(
    kyvvu_instance: Any,
    template: Optional[BehaviorTemplate],
    func: Callable[..., Any],
    args: tuple,  # type: ignore[type-arg]
    kwargs: dict,  # type: ignore[type-arg]
    _kind: ActionKind,
    _verb: Optional[Verb],
    step_name: Optional[str],
    properties: Optional[Dict[str, Any]],
    meta: Optional[Dict[str, Any]],
    capture_input: bool,
    agent_id: str,
    task_id: str,
) -> tuple[Behavior, EvalContext, Dict[str, Any]]:
    """Build the intent, evaluation context and template completion defaults.

    Shared by both sync and async wrappers.
    """
    event_context: Dict[str, Any] = {
        "kind": _kind.value,
        "name": func.__name__,
    }
    if _verb is not None:
        event_context["verb"] = _verb.value

    input_data: Optional[Dict[str, Any]] = None
    if capture_input:
        input_data = _capture_input(func, args, kwargs)
    if input_data:
        event_context["kwargs"] = input_data

    matched = template.match(event_context) if template is not None else None

    overrides: Dict[str, Any] = {}
    if step_name is not None:
        overrides["step_name"] = step_name
    if properties is not None:
        overrides["properties"] = properties
    if matched and overrides:
        merged = deep_merge(matched, overrides)
    elif matched:
        merged = matched
    else:
        merged = {"kind": _kind.value, "step_name": step_name or func.__name__}
        if _verb is not None:
            merged["verb"] = _verb.value
        if properties:
            merged["properties"] = properties

    merged = BehaviorTemplate.copy_payload(merged, input_data)
    input_data = merged.get("input")

    resolved_kind = ActionKind(merged.get("kind", _kind.value))
    raw_verb = merged.get("verb")
    resolved_verb = Verb(raw_verb) if raw_verb else _verb

    # Template rules can extract properties from the call's arguments, so they
    # are captured values: coerce them rather than fail the call. The caller's
    # own ``properties`` were checked strictly at decoration time, so coercion
    # leaves them unchanged.
    resolved_properties = dict(to_ijson_capture(merged.get("properties") or {}))
    if resolved_kind is ActionKind.step_gate:
        if "guard" in resolved_properties:
            raise ValueError("step.gate uses properties.kind and output.decision, not properties.guard")
        resolved_properties.setdefault("kind", "human")
        if resolved_properties["kind"] not in {"human", "guardrail"}:
            raise ValueError("step.gate properties.kind must be human or guardrail")

    intended = Behavior(
        agent_id=agent_id,
        task_id=task_id,
        kind=resolved_kind,
        verb=resolved_verb,
        # A function name (or a template rendering of one) is not the
        # caller's to fix: normalise it rather than fail the call.
        step_name=capture_step_name(
            merged.get("step_name") or step_name or func.__name__, fallback=resolved_kind.value
        ),
        properties=resolved_properties,
        meta=meta,
        input=input_data,
    )

    intended = intended.with_trusted_step_name(capture_step_name(step_name or func.__name__))

    context = kyvvu_instance.make_eval_context(agent_id, task_id)

    return intended, context, dict(to_ijson_capture(merged.get("output") or {}))


def _handle_task_step(
    kv: Any,
    kind: ActionKind,
    func: Callable[..., Any],
    args: tuple,  # type: ignore[type-arg]
    kwargs: dict,  # type: ignore[type-arg]
) -> Any:
    """Delegate task-lifecycle step types to the programmatic task API.

    The function body is executed, but all Behavior construction and
    runner interaction is handled by the corresponding task method.
    Framework-specific context (function name, captured kwargs) is
    passed through for template matching.
    """
    # Build context from the decorated function so the template
    # can extract rich properties (function name, kwargs, etc.)
    captured = _capture_input(func, args, kwargs)
    task_context: Dict[str, Any] = {"name": func.__name__}
    if captured:
        task_context["kwargs"] = captured

    if kind == ActionKind.task_start:
        kv.start_task(context=task_context)
        return func(*args, **kwargs)
    elif kind == ActionKind.task_end:
        result = func(*args, **kwargs)
        kv.end_task(context=task_context)
        return result
    elif kind == ActionKind.task_error:
        result = func(*args, **kwargs)
        kv.error_task(context=task_context)
        return result
    elif kind == ActionKind.task_idle:
        # The task stays open across an idle period — mark it, then run.
        kv.idle_task(context=task_context)
        return func(*args, **kwargs)
    else:
        raise ValueError(f"Unknown task step type: {kind}")


async def _handle_task_step_async(
    kv: Any,
    kind: ActionKind,
    func: Callable[..., Any],
    args: tuple,  # type: ignore[type-arg]
    kwargs: dict,  # type: ignore[type-arg]
) -> Any:
    """Async version of _handle_task_step -- awaits the decorated function."""
    captured = _capture_input(func, args, kwargs)
    task_context: Dict[str, Any] = {"name": func.__name__}
    if captured:
        task_context["kwargs"] = captured

    if kind == ActionKind.task_start:
        kv.start_task(context=task_context)
        return await func(*args, **kwargs)
    elif kind == ActionKind.task_end:
        result = await func(*args, **kwargs)
        kv.end_task(context=task_context)
        return result
    elif kind == ActionKind.task_error:
        result = await func(*args, **kwargs)
        kv.error_task(context=task_context)
        return result
    elif kind == ActionKind.task_idle:
        # The task stays open across an idle period — mark it, then run.
        kv.idle_task(context=task_context)
        return await func(*args, **kwargs)
    else:
        raise ValueError(f"Unknown task step type: {kind}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _capture_input(func: Callable[..., Any], args: tuple, kwargs: dict) -> Optional[Dict[str, Any]]:  # type: ignore[type-arg]
    """Bind *args/**kwargs to parameter names using ``inspect.signature``.

    Falls back to a raw positional/keyword dict on binding failure.

    Args:
        func: The function whose signature is used for binding.
        args: Positional arguments passed to the function.
        kwargs: Keyword arguments passed to the function.

    Returns:
        Dict mapping parameter names to JSON-serialisable values,
        including an empty dict when there are no arguments.
    """
    try:
        sig = inspect.signature(func)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        filtered: Dict[str, Any] = {
            k: to_ijson_capture(v)
            for k, v in bound.arguments.items()
            if k not in ("self", "cls")
        }
        return filtered
    except Exception:
        return {"args": to_ijson_capture(args), "kwargs": to_ijson_capture(kwargs)}


def _safe_json(obj: Any) -> Any:
    """Convert *obj* to I-JSON for capture, with the decorator's size limits.

    Delegates to :func:`kyvvu_engine.to_ijson_capture`, which documents every
    conversion. Never raises: an argument or return value the engine could not
    store must not fail the decorated call.

    Args:
        obj: Any Python value.

    Returns:
        An I-JSON value.
    """
    return to_ijson_capture(obj, truncate=True)
