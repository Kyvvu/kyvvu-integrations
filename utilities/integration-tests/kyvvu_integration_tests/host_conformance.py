"""Real host drivers. Only clocks and generated identities are deterministic.

Policy loading, evaluation, recording and exporting use the installed engine.
No runtime verdict is substituted. Terminal aborts are observed at the host boundary.
"""
from __future__ import annotations

from contextlib import nullcontext

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from contextvars import copy_context
from dataclasses import replace
from datetime import datetime
from importlib import import_module
import inspect
import re
import tempfile
import urllib.request
from uuid import NAMESPACE_URL, uuid5
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import patch

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.conformance import ConformanceEvidence, Observation


def wire(behavior: Any) -> dict[str, Any]:
    result: dict[str, Any] = behavior.model_dump(mode="json", exclude_none=True)
    result["timestamp"] = result["timestamp"].replace("+00:00", "Z")
    meta = result.get("meta", {})
    if "parent_task_id" in meta:
        result["parent_task_id"] = meta["parent_task_id"]
    return result


class Replay:
    """Observe the runner boundary without replacing its behavior or verdict."""

    def __init__(self, path: Path, *, runner_only: bool = False, **client_options: Any) -> None:
        self.case = read_yaml(path)
        self.current: dict[str, Any] = {}
        self.following: dict[str, Any] = {}
        self.observations: list[Observation] = []
        self.exported: list[dict[str, Any]] = []
        self.ran = False
        self.stack = ExitStack()
        engine = import_module("kyvvu_engine")
        temporary = self.stack.enter_context(tempfile.TemporaryDirectory(prefix="kc"))
        unavailable = self.case.get("source") == "unavailable"
        settings = engine.KyvvuSettings(
            api_key="", api_url="", policies=None if unavailable else [self.case["policy"]],
            policy_file="", policy_cache_path=str(Path(temporary) / "absent.json"), log_location="none",
            incident_location="none", sweep_enabled=False, max_clock_skew_seconds=10**12,
            fail_mode=self.case.get("fail_mode", "closed"),
        )
        self.client: Any = None
        if runner_only:
            self.runner = engine.KyvvuRunner(settings=settings)
        else:
            agent: dict[str, Any] = next((step["action"].get("properties", {}).get("agent", {})
                          for step in self.case["action_sequence"]
                          if step.get("action", {}).get("kind") == "task.start"), {})
            self.client = import_module("kyvvu").Kyvvu(
                agent_id="agent", settings=settings,
                risk_classification=agent.get("risk_classification", "minimal"),
                framework=agent.get("framework"), agent_version=agent.get("version"),
                **client_options,
                read_only_tools=[host_tool_name(step["action"]) for step in self.case["action_sequence"]
                                 if step.get("action", {}).get("verb") == "GET"],
                write_tools=[host_tool_name(step["action"]) for step in self.case["action_sequence"]
                             if step.get("action", {}).get("verb") in {"POST", "PATCH", "DELETE"}],
            )
            if agent.get("environment"):
                self.client._settings = replace(self.client._settings, environment=agent["environment"])
            if unavailable:
                self.client._runner = engine.KyvvuRunner(settings=settings)
            self.runner = self.client.runner
        self.platform_callers: list[str] = []
        urlopen = urllib.request.urlopen

        def transport(*args: Any, **kwargs: Any) -> Any:
            frame = inspect.currentframe()
            caller = frame.f_back if frame is not None else None
            self.platform_callers.append(str(caller.f_globals.get("__name__", "")) if caller else "unknown")
            return urlopen(*args, **kwargs)

        self.stack.enter_context(patch.object(urllib.request, "urlopen", transport))
        self.runner._exporters.append(self)
        self.stack.callback(self.runner.stop)
        evaluate = self.runner.evaluate
        record = self.runner.record

        def observe(behavior: Any, context: Any = None) -> Any:
            try:
                result = evaluate(behavior, context)
            except engine.KyvvuBlockedError as blocked:
                asks = engine.harness_decision(
                    blocked.result.action, blocked.result.policies, can_show_warning=True) == "ask"
                self.observations.append(Observation(
                    wire(behavior), blocked.result.action.value, False, needs_only_approval=asks))
                raise
            self.observations.append(Observation(wire(behavior), result.action.value, False))
            return result

        def completed(behavior: Any, context: Any = None) -> Any:
            result = record(behavior, context)
            if (behavior.kind.value.startswith("task.")
                    and self.current.get("action", {}).get("kind") == behavior.kind.value):
                if not any(item.intended.get("kind") == behavior.kind.value
                           and item.intended.get("task_id") == behavior.task_id for item in self.observations):
                    # Terminal boundaries are unconditional records in this host.
                    self.observations.append(Observation(wire(result), "allow", True))
            for index in range(len(self.observations) - 1, -1, -1):
                item = self.observations[index]
                if behavior.action_id and item.intended.get("action_id") == behavior.action_id:
                    self.observations[index] = replace(item, intended=wire(result))
                    break
            return result

        self.stack.enter_context(patch.object(self.runner, "evaluate", observe))
        self.stack.enter_context(patch.object(self.runner, "record", completed))
        if self.client is not None:
            step_evaluate = self.client.evaluate_step

            def observe_guarded_step(behavior: Any, context: Any) -> Any:
                before = len(self.observations)
                try:
                    return step_evaluate(behavior, context)
                except engine.KyvvuBlockedError as blocked:
                    # A refused declared identity is blocked and recorded before
                    # policy preflight; it still has real host/engine evidence.
                    if len(self.observations) == before:
                        self.observations.append(Observation(wire(behavior), blocked.result.action.value, False))
                    raise

            self.stack.enter_context(patch.object(self.client, "evaluate_step", observe_guarded_step))
            pending_evaluate = self.client.evaluate_pending_gate

            def observe_question(behavior: Any, context: Any) -> Any:
                before = len(self.observations)
                result = pending_evaluate(behavior, context)
                if len(self.observations) == before:
                    self.observations.append(Observation(wire(behavior), result.action.value, False))
                return result

            self.stack.enter_context(patch.object(self.client, "evaluate_pending_gate", observe_question))
            context_factory = self.client.make_eval_context

            def context(agent_id: str, task_id: str) -> Any:
                return context_factory(agent_id, task_id).model_copy(update={
                    **self.case.get("context", {}), **self.current.get("context", {}),
                })

            self.stack.enter_context(patch.object(self.client, "make_eval_context", context))

    runs_inline = True

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.exported.extend({**step, "agent_id": agent_id, "task_id": task_id} for step in steps)
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        pass

    def entropy(self, module: str) -> None:
        behavior_type = import_module("kyvvu_engine").Behavior

        def capture(**kwargs: Any) -> Any:
            action = self.current.get("action", {})
            next_action = self.following.get("action", {})
            if kwargs.get("kind") != action.get("kind") and kwargs.get("kind") == next_action.get("kind"):
                self.current = self.following
                action = next_action
            # Host constructs every semantic field. Freeze only the clock and
            # random id, as a deterministic host would supply them.
            if action:
                kwargs["timestamp"] = datetime.fromisoformat(action["timestamp"].replace("Z", "+00:00"))
                if kwargs.get("kind") == action.get("kind") and "action_id" in action:
                    kwargs["action_id"] = action["action_id"]
            return behavior_type(**kwargs)

        self.stack.enter_context(patch.object(import_module(module), "Behavior", capture))

    def finish(self) -> ConformanceEvidence:
        tasks = {step["action"]["task_id"] for step in self.case["action_sequence"] if "action" in step}
        for task_id in tasks:
            if self.runner.is_task_open(task_id):
                if self.client is not None:
                    self.client.abandon_pending_gates(task_id)
                self.runner.end_task(task_id, "agent")
        self.runner.flush()
        return ConformanceEvidence(self.observations, self.exported, self.platform_callers)


def decorator(path: Path) -> ConformanceEvidence:
    # Configure receipt semantics through the decorator's public template
    # argument before constructing its bound step factory.
    receipts = [{
        "id": f"receipt_{index}", "match": {"name": step["action"]["step_name"]},
        "behavior": {**action_fields(step["action"]), "output": {"status": "received"}},
    } for index, step in enumerate(read_yaml(path)["action_sequence"])
        if step.get("action", {}).get("output", {}).get("status") == "received"]
    template = import_module("kyvvu.templates").load("decorator").overlay({"rules": receipts}, extend=True)
    replay = Replay(path, template=template)
    try:
        if any("registration" in step for step in replay.case["action_sequence"]):
            return registration(path, "decorator")
        replay.entropy("kyvvu._decorator")
        replay.entropy("kyvvu.core")
        return asyncio.run(_decorated_sequence(replay))
    finally:
        replay.stack.close()
        import_module("kyvvu._task_context")._current_task_id.set(None)


async def _decorated_sequence(replay: Replay) -> ConformanceEvidence:
    engine = import_module("kyvvu_engine")
    pending: list[asyncio.Task[Any]] = []
    try:
        for step in replay.case["action_sequence"]:
            if "end_task" in step:
                replay.client.abandon_pending_gates(step["end_task"])
                replay.runner.end_task(step["end_task"], "agent")
                replay.client._active_tasks.discard(step["end_task"])
                continue
            replay.current = step
            action = step["action"]
            if action["kind"] != "task.start" and action["task_id"] not in replay.client.active_task_ids:
                replay.runner.restore_task(action["task_id"], "agent")
                replay.client._active_tasks.add(action["task_id"])
            if action["task_id"] in replay.client.active_task_ids:
                replay.client.resume_task(action["task_id"])
            replay.ran = False

            def operation(**kwargs: Any) -> Any:
                replay.ran = True
                if action.get("output", {}).get("decision") == "deny":
                    raise RuntimeError("human denied the gate")
                output = action.get("output", {})
                if "error" in output:
                    raise RuntimeError(output["error"])
                return output.get("result")

            async def waiting(**kwargs: Any) -> None:
                replay.ran = True
                await asyncio.Future[None]()

            function: Any = waiting if step.get("pending") else operation
            function.__name__ = action["step_name"]
            function.__signature__ = inspect.Signature([
                inspect.Parameter(key, inspect.Parameter.KEYWORD_ONLY) for key in action.get("input", {})
            ])
            if action["kind"].startswith("task."):
                replay.client._template = replay.client._template.overlay({"rules": [{
                    "id": "case_boundary", "match": {"kind": action["kind"]},
                    "behavior": {key: action[key] for key in ("kind", "step_name", "properties") if key in action},
                }]}, extend=True)
            perform = replay.client.step(
                action["kind"], action.get("verb"), step_name=action["step_name"],
                properties=action.get("properties"),
            )(function)
            before = len(replay.observations)
            try:
                identity = (patch.object(import_module("kyvvu.core"), "uuid4", return_value=action["task_id"])
                            if action["kind"] == "task.start" else nullcontext())
                with identity:
                    result = perform(**action.get("input", {}))
                if step.get("pending"):
                    task = asyncio.create_task(result)
                    pending.append(task)
                    await asyncio.sleep(0)
                    if task.done():
                        task.result()
            except engine.KyvvuBlockedError:
                pass
            except RuntimeError:
                output = action.get("output", {})
                if output.get("decision") != "deny" and "error" not in output:
                    raise
            if len(replay.observations) != before + 1:
                raise AssertionError("decorated call did not hand exactly one action to the engine")
            replay.observations[-1] = replace(replay.observations[-1], body_executed=replay.ran)
        return replay.finish()
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


def callbacks(path: Path, *, graph: bool = False) -> ConformanceEvidence:
    replay = Replay(path)
    try:
        steps = replay.case["action_sequence"]
        if any("registration" in step for step in steps):
            return registration(path, "langgraph" if graph else "langchain")
        module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
        handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
        handler = handler_type(replay.client)
        replay.entropy("kyvvu.integrations._base")
        replay.entropy("kyvvu.core")
        base_template = handler.template
        host = "langgraph" if graph else "langchain"
        reason = callback_applicability(steps, host)
        if reason:
            return ConformanceEvidence([], [], [], not_applicable=reason)
        boundary_rules = []
        for step in steps:
            action = step.get("action", {})
            event = {"task.start": "on_chain_start", "task.end": "on_chain_end"}.get(action.get("kind"))
            if action.get("kind") == "step.message" and action.get("step_name") in {"user_input", "agent_response"}:
                event = "on_message_in" if action.get("verb") == "GET" else "on_message_out"
            if event:
                boundary_rules.append({"id": event, "match": {"event": event},
                                       "behavior": action_fields(action)})
        if boundary_rules:
            base_template = base_template.overlay({"rules": boundary_rules}, extend=True)
        releases: list[Event] = []
        with ThreadPoolExecutor(max_workers=max(1, sum(bool(step.get("pending")) for step in steps))) as pool:
            try:
                _callback_sequence(replay, handler, base_template, steps, graph, pool, releases)
                evidence = replay.finish()
                return replace(evidence, observations=list(evidence.observations), exported=list(evidence.exported))
            finally:
                for release in releases:
                    release.set()
    finally:
        replay.stack.close()
        import_module("kyvvu._task_context")._current_task_id.set(None)


MIDDLEWARE_BLOCK_REFERENCE = (
    "https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/docs/index.md#agent-middleware"
)


def middleware(path: Path) -> ConformanceEvidence:
    """Replay a case through ``KyvvuMiddleware``: its hooks wrap real tool and model calls in a graph node.

    By default a block ends the run of the middleware and closes its task, so a case is
    replayed up to its first block.
    """
    replay = Replay(path)
    try:
        steps = replay.case["action_sequence"]
        if any("registration" in step for step in steps):
            return registration(path, "langchain")
        reason = middleware_applicability(steps)
        if reason:
            return ConformanceEvidence([], [], [], not_applicable=reason)
        module = import_module("kyvvu_langchain.middleware")
        ours = module.KyvvuMiddleware(replay.client)
        # The middleware names a task with a UUID of its own. A case names its tasks, and the
        # handler reads a run id as text, so the fixture's names pass through unchanged.
        replay.stack.enter_context(patch.object(module, "UUID", str))
        replay.entropy("kyvvu.integrations._base")
        replay.entropy("kyvvu.core")
        releases: list[Event] = []
        with ThreadPoolExecutor(max_workers=max(1, sum(bool(step.get("pending")) for step in steps))) as pool:
            try:
                _callback_sequence(replay, ours._handler, ours._handler.template, steps, True, pool, releases, ours)
                evidence = replay.finish()
                return replace(evidence, observations=list(evidence.observations), exported=list(evidence.exported),
                               stops_on_block=True, block_reference=MIDDLEWARE_BLOCK_REFERENCE)
            finally:
                for release in releases:
                    release.set()
    finally:
        replay.stack.close()
        import_module("kyvvu._task_context")._current_task_id.set(None)


def middleware_applicability(steps: list[dict[str, Any]]) -> str | None:
    for step in steps:
        action = step.get("action", {})
        if action.get("kind", "").startswith("task."):
            return ("KyvvuMiddleware opens and closes a task around a create_agent run, with the agent's messages "
                    "as input and each model call as a step; a recorded task boundary cannot be replayed "
                    "without that run.")
        if action.get("kind") == "step.model" and set(action.get("input", {})) - {"prompts"}:
            return "Case input keys cannot be emitted by this host callback's ['prompts'] envelope."
    return None


def host_run(operation: Any, config: dict[str, Any], graph: bool, argument: Any = None,
             node_name: str = "operation") -> Any:
    """Dispatch through the host; graph operations always run inside compiled nodes."""
    if not graph:
        return operation()
    api = import_module("langgraph.graph")
    builder = api.StateGraph(dict)

    def node(state: dict[str, Any]) -> dict[str, Any]:
        result = operation()
        return result if isinstance(result, dict) else {}

    builder.add_node(node_name, node)
    builder.add_edge(api.START, node_name)
    builder.add_edge(node_name, api.END)
    return builder.compile().invoke(argument or {}, config=config)


def _callback_sequence(replay: Replay, handler: Any, base_template: Any, steps: list[dict[str, Any]],
                       graph: bool, pool: ThreadPoolExecutor, releases: list[Event], ours: Any = None) -> None:
    """Replay *steps* through the handler's callbacks, or through the hooks of the middleware *ours*."""
    consumed = -1
    for index, step in enumerate(steps):
        if index <= consumed:
            continue
        if ours is not None and any(item.decision == "block" for item in replay.observations):
            # The block ended the run of the middleware.
            return
        if "end_task" in step:
            replay.client.abandon_pending_gates(step["end_task"])
            replay.runner.end_task(step["end_task"], "agent")
            replay.client._active_tasks.discard(step["end_task"])
            continue
        action = step["action"]
        if any(item.intended.get("action_id") == action.get("action_id") for item in replay.observations):
            continue
        replay.current = step
        replay.following = steps[index + 1] if index + 1 < len(steps) else {}
        kind = action["kind"]
        if kind == "task.start":
            end = next(position for position in range(index + 1, len(steps))
                       if steps[position].get("action", {}).get("kind") == "task.end"
                       and steps[position]["action"]["task_id"] == action["task_id"])
            consumed = end
            _callback_lifecycle(replay, handler, base_template, steps[index:end + 1], graph, pool, releases)
            continue
        if (kind == "step.gate" and not step.get("pending")
                and replay.case["policy"].get("params", {}).get("bind") != "action"):
            # Native per-call approval and the protected callback must run in
            # the same resumed node's execution context.
            def remaining() -> None:
                # This continuation already runs inside the real resumed graph.
                _callback_sequence(replay, handler, base_template, steps[index + 1:], False, pool, releases, ours)

            _callback_operation(replay, handler, base_template, step, graph, pool, releases,
                                continuation=remaining, ours=ours)
            return
        _callback_operation(replay, handler, base_template, step, graph, pool, releases, ours=ours)


def _callback_lifecycle(replay: Replay, handler: Any, base_template: Any, steps: list[dict[str, Any]],
                        graph: bool, pool: ThreadPoolExecutor, releases: list[Event]) -> None:
    engine = import_module("kyvvu_engine")
    action = steps[0]["action"]
    outbound, boundary = steps[-2], steps[-1]
    entered = False
    returned = False

    def workflow(inputs: Any) -> Any:
        nonlocal entered
        entered = True
        for ordinal, observed in enumerate(replay.observations):
            if (observed.intended.get("task_id") == action["task_id"]
                    and (observed.intended.get("kind") == "task.start"
                         or observed.intended.get("action_id") == steps[1]["action"]["action_id"])):
                replay.observations[ordinal] = replace(observed, body_executed=True)
        _callback_sequence(replay, handler, base_template, steps[2:-2],
                           graph, pool, releases)
        handler.template = base_template
        replay.current, replay.following = outbound, boundary
        return outbound["action"].get("input", {}).get("outputs", {})

    handler.template = base_template
    root_config = {"callbacks": [handler], "run_id": action["task_id"]}
    inputs = steps[1]["action"].get("input", {}).get("inputs", {})
    try:
        if graph:
            host_run(lambda: workflow(inputs), root_config, True, inputs)
        else:
            import_module("langchain_core.runnables").RunnableLambda(workflow).invoke(inputs, root_config)
        returned = True
    except engine.KyvvuBlockedError:
        pass
    if entered and returned:
        for ordinal, observed in enumerate(replay.observations):
            if (observed.intended.get("task_id") == action["task_id"]
                    and (observed.intended.get("kind") == "task.end"
                         or observed.intended.get("action_id") == outbound["action"]["action_id"])
                    and observed.decision != "block"):
                replay.observations[ordinal] = replace(observed, body_executed=True)


def _callback_operation(replay: Replay, handler: Any, base_template: Any, step: dict[str, Any],
                        graph: bool, pool: ThreadPoolExecutor, releases: list[Event], *,
                        continuation: Callable[[], None] | None = None, ours: Any = None) -> None:
    engine = import_module("kyvvu_engine")
    action = step["action"]
    kind = action["kind"]
    task_id, action_id = action["task_id"], action["action_id"]
    if task_id not in replay.client.active_task_ids:
        replay.runner.restore_task(task_id, "agent")
        replay.client._active_tasks.add(task_id)
        handler.owned_tasks.add(task_id)
        handler.resolve_root(task_id, None, opening_root=True)
    replay.client.resume_task(task_id)
    if kind == "step.gate":
        native_gate(replay, handler, action, continuation=continuation)
        return
    prompts = action.get("input", {}).get("prompts", ["local"])
    event = "on_tool_start"
    if kind == "step.model":
        # The model of an agent is a chat model, so the middleware wraps only those.
        event = "on_chat_model_start" if len(prompts) > 1 or ours is not None else "on_llm_start"
    handler.template = base_template.overlay({"rules": [{
        "id": "case_action", "match": {"event": event},
        "behavior": {key: action[key] for key in ("kind", "verb", "step_name", "properties") if key in action},
    }]}, extend=True)
    before = len(replay.observations)
    manager_type = import_module("langchain_core.callbacks").CallbackManager
    manager = manager_type([handler], parent_run_id=task_id)
    host_id = uuid5(NAMESPACE_URL, f"{task_id}:{action_id}")
    # The middleware attaches its own callback to the node, so its runs get no handler here.
    config = {"callbacks": manager, "run_id": host_id, "run_name": action["step_name"]} if ours is None else {}
    state = {"messages": [], "kyvvu_task_id": task_id}

    started, release = Event(), Event()
    pending_body = bool(step.get("pending"))

    def body(*args: Any, **kwargs: Any) -> Any:
        started.set()
        if pending_body and not release.wait(timeout=30):
            raise TimeoutError("pending host operation was not released")
        if "error" in action.get("output", {}):
            raise RuntimeError(action["output"]["error"])
        return action.get("output", {}).get("result", "local")

    def perform() -> Any:
        if event == "on_chat_model_start":
            model_type = import_module("langchain_core.language_models.fake_chat_models").FakeListChatModel
            def provider_metadata(*args: Any, **kwargs: Any) -> dict[str, Any]:
                return {"ls_provider": action.get("properties", {}).get("provider", "local")}

            scripted = type("ConformanceChatModel", (model_type,), {
                "_call": body, "_get_ls_params": provider_metadata,
            })
            message_type = import_module("langchain_core.messages").HumanMessage
            # The policy fixture stores the host's str(message) capture.
            # A local message view retains that exact serialized surface.
            captured_message = type("CapturedMessage", (message_type,), {
                "__str__": lambda message: message.content,
            })
            model = scripted(name=action["step_name"], responses=["local"])
            messages = [captured_message(content=prompt) for prompt in prompts]
            if ours is None:
                model.invoke(messages, config=config)
            else:
                request = import_module("langchain.agents.middleware").ModelRequest(
                    model=model, messages=messages, state=state, runtime=None,
                )
                ours.wrap_model_call(request, lambda wrapped: wrapped.model.invoke(wrapped.messages))
        elif kind == "step.model":
            model_type = import_module("langchain_core.language_models.fake").FakeListLLM
            scripted = type("ConformanceModel", (model_type,), {"_call": body})
            model = scripted(name=action["step_name"], responses=["local"])
            model.generate(action.get("input", {}).get("prompts", ["local"]),
                           callbacks=manager, run_id=host_id, run_name=action["step_name"])
        elif ours is not None:
            # LangGraph's own tool node, as create_agent uses it; the arguments are the case's input by name.
            arguments = action.get("input", {})
            schema = {"type": "object", "properties": {name: {} for name in arguments}}
            tool = import_module("langchain_core.tools").StructuredTool(
                name=host_tool_name(action), func=body, description="Local conformance operation", args_schema=schema,
            )
            call = {"name": tool.name, "args": arguments, "id": str(host_id), "type": "tool_call"}
            message = import_module("langchain_core.messages").AIMessage("", tool_calls=[call])
            node = import_module("langgraph.prebuilt").ToolNode([tool], wrap_tool_call=ours.wrap_tool_call)
            node.invoke({**state, "messages": [message]})
        else:
            tool = import_module("langchain_core.tools").Tool(
                name=host_tool_name(action), func=body, description="Local conformance operation",
            )
            tool.invoke(action.get("input", {}).get("input", "local"), config=config)
    node_name = action.get("properties", {}).get("langgraph", {}).get("node_name", "operation")
    # The middleware attaches its callback to the node of a call, so each call gets a node of its own.
    graph = graph or ours is not None
    native: str | None = None
    try:
        if step.get("pending"):
            context = copy_context()
            future = pool.submit(context.run, host_run, perform, config, graph, None, node_name)
            releases.append(release)
            while not started.wait(timeout=0.01):
                if future.done():
                    future.result()
                    break
            if future.done():
                future.result()
        else:
            host_run(perform, config, graph, node_name=node_name)
    except engine.KyvvuBlockedError as blocked:
        native = f"{type(blocked).__module__}.{type(blocked).__qualname__}"
    if ours is not None and native is not None:
        # The block ended the run, and the middleware closed the task with task.error.
        # That boundary is the middleware's own and no action of the case.
        closing = replay.observations[before + 1:]
        if not all(item.intended.get("kind") == "task.error" and item.intended.get("task_id") == task_id
                   for item in closing):
            raise AssertionError("the middleware evaluated another action after its block")
        del replay.observations[before + 1:]
    if len(replay.observations) != before + 1:
        raise AssertionError("host callback did not evaluate exactly one action")
    replay.observations[-1] = replace(
        replay.observations[-1], body_executed=started.is_set(),
        native_exception=native if ours is not None else None,
    )


def langgraph(path: Path) -> ConformanceEvidence:
    return callbacks(path, graph=True)


def crewai(path: Path) -> ConformanceEvidence:
    """Run the sequence in a real Crew with a local provider and real tools."""
    from kyvvu_integration_tests.crew_conformance import run

    return run(path)


def acs(path: Path) -> ConformanceEvidence:
    from kyvvu_integration_tests.agent_conformance import run

    return run(path, 'acs')


def claude(path: Path) -> ConformanceEvidence:
    from kyvvu_integration_tests.agent_conformance import run

    return run(path, 'claude')


def registration(path: Path, framework: str) -> ConformanceEvidence:
    """Public framework registration, with a deterministic platform transport."""
    import json

    case = read_yaml(path)
    engine = import_module("kyvvu_engine")
    platform = import_module("kyvvu_engine.io.platform")
    observations: list[Observation] = []
    callers: list[str] = []

    def called() -> None:
        frame = inspect.currentframe()
        parent = frame.f_back.f_back if frame is not None and frame.f_back is not None else None
        callers.append(str(parent.f_globals.get("__name__", "")) if parent else "unknown")

    def register_http(client: Any, body: bytes) -> dict[str, Any]:
        called()
        return {**json.loads(body), "agent_id": "agent"}

    def fetch_pages(client: Any, *args: Any, **kwargs: Any) -> Any:
        called()
        return [case["policy"]], "agent", ""

    with tempfile.TemporaryDirectory(prefix="cr") as temporary, ExitStack() as stack:
        stack.enter_context(patch.object(platform, "_cache_path", return_value=Path(temporary) / "registration.json"))
        stack.enter_context(patch.object(engine.PlatformClient, "_register_agent_http", register_http))
        stack.enter_context(patch.object(engine.PlatformClient, "_fetch_policy_pages", fetch_pages))
        client = import_module("kyvvu").Kyvvu(framework=framework, settings=engine.KyvvuSettings(
            api_key="conformance-fixture", api_url="https://platform.invalid", agent_key="conformance-fixture",
            policy_cache_path=str(Path(temporary) / "policies.json"), log_location="none", incident_location="none",
        ))
        runner = client.runner
        stack.callback(runner.stop)
        evaluate = runner.evaluate_registration

        def observe(data: dict[str, Any], context: Any) -> Any:
            try:
                result = evaluate(data, context)
            except engine.KyvvuBlockedError as blocked:
                observations.append(Observation(data, blocked.result.action.value, False))
                raise
            observations.append(Observation(data, result.action.value, True))
            return result

        stack.enter_context(patch.object(runner, "evaluate_registration", observe))
        for step in case["action_sequence"]:
            try:
                client.register_agent(**step["registration"])
            except engine.KyvvuBlockedError:
                pass
        runner.flush()
    return ConformanceEvidence(observations, [], callers)


def action_fields(action: dict[str, Any]) -> dict[str, Any]:
    return {key: action[key] for key in ("kind", "verb", "step_name", "properties") if key in action}


def callback_applicability(steps: list[dict[str, Any]], host: str) -> str | None:
    for index, step in enumerate(steps):
        action = step.get("action", {})
        if action.get("kind") == "task.start":
            framework = action.get("properties", {}).get("agent", {}).get("framework")
            if framework and framework != host:
                return f"Recorded task.start identifies {framework}; this host always identifies itself as {host}."
            incoming = steps[index + 1].get("action", {}) if index + 1 < len(steps) else {}
            if incoming.get("kind") != "step.message" or incoming.get("verb") != "GET":
                return "A root host run always emits its inbound message after task.start; this case omits that event."
        if action.get("kind") == "task.end":
            outgoing = steps[index - 1].get("action", {}) if index else {}
            if outgoing.get("kind") != "step.message" or outgoing.get("verb") != "POST":
                return "A root host run always emits its outbound message before task.end; this case omits that event."
        allowed = {"prompts"} if action.get("kind") == "step.model" else {"input"}
        if action.get("kind") == "step.message":
            allowed = {"inputs", "outputs"}
        if set(action.get("input", {})) - allowed:
            return f"Case input keys cannot be emitted by this host callback's {sorted(allowed)} envelope."
    return None


def native_gate(replay: Replay, handler: Any, action: dict[str, Any], *,
                continuation: Callable[[], None] | None = None) -> None:
    graph = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    memory = import_module("langgraph.checkpoint.memory")

    named = replay.case["policy"].get("params", {}).get("bind") == "action"
    intended = replay.client.start_gate(action["step_name"], properties=action.get("properties")) if named else None

    def approve(state: dict[str, Any]) -> dict[str, Any]:
        if intended is not None:
            # This fixture deliberately approves a named, possibly later call.
            # The public split-phase gate API preserves that relation; the
            # convenience approval() API instead identifies its next call.
            for index, observed in enumerate(replay.observations):
                if observed.intended.get("action_id") == intended.action_id:
                    replay.observations[index] = replace(observed, body_executed=True)
            answer = types.interrupt({
                "name": action["step_name"], "approves": action.get("properties", {}).get("approves"),
            })
            replay.client.finish_gate(intended, answer)
            return state
        before = len(replay.observations)
        try:
            handler.approval("Conformance human decision", name=action["step_name"])
        finally:
            for index in range(before, len(replay.observations)):
                replay.observations[index] = replace(replay.observations[index], body_executed=True)
        if continuation is not None:
            continuation()
        return state

    builder = graph.StateGraph(dict)
    builder.add_node("approval", approve)
    builder.add_edge(graph.START, "approval")
    builder.add_edge("approval", graph.END)
    application = builder.compile(checkpointer=memory.InMemorySaver())
    config = {"configurable": {"thread_id": action["action_id"]}}
    result = application.invoke({}, config=config)
    if not result.get("__interrupt__"):
        raise AssertionError("native approval did not interrupt the host")
    if not replay.current.get("pending"):
        answer = action["output"]["decision"] == "pass"
        application.invoke(types.Command(resume=answer if named else import_module("kyvvu_langchain").approval_answer(
            result["__interrupt__"][0].value, answer)), config=config)


def crew_applicability(steps: list[dict[str, Any]]) -> str | None:
    for index, step in enumerate(steps):
        action = step.get("action", {})
        kind = action.get("kind")
        if kind == "task.start":
            framework = action.get("properties", {}).get("agent", {}).get("framework")
            if framework and framework != "crewai":
                return (f"Recorded task.start identifies {framework}; "
                        "the CrewAI listener always identifies itself as crewai.")
            incoming = steps[index + 1].get("action", {}) if index + 1 < len(steps) else {}
            if incoming.get("kind") != "step.message" or incoming.get("verb") != "GET":
                return "A crew kickoff always emits its inbound message after task.start; this case omits that event."
        allowed = {"messages"} if kind == "step.model" else {"tool_args"}
        if kind == "step.message":
            allowed = {"inputs", "outputs"}
        if set(action.get("input", {})) - allowed:
            return f"Case input keys cannot be emitted by the CrewAI {sorted(allowed)} callback envelope."
    return None


def host_tool_name(action: dict[str, Any]) -> str:
    """Separate read and write host tools may share one template step name."""
    return re.sub(r"[^a-z0-9]+", "_", f"{action['step_name']}_{action.get('verb', 'call')}".lower()).strip("_")
