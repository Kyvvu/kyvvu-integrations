"""Replay drivers for the six reference integrations; imports are lazy.

The shared suite accepts any replay callable. These drivers exercise the public
capture entry points of the integrations shipped alongside the factory.
"""
from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

def framework_client(path: Path, *, decorator_template: bool = False) -> Any:
    kyvvu = import_module("kyvvu")
    settings = import_module("kyvvu_engine").KyvvuSettings(
        api_key="", log_location="none", template_location=str(path),
    )
    client = kyvvu.Kyvvu(
        settings=settings, agent_id="offline-contract",
        template=kyvvu.default_template if decorator_template else None,
    )
    client._runner = MagicMock()
    schemas = import_module("kyvvu_engine.schemas")
    client._runner.evaluate.return_value = schemas.EvalResult(action=schemas.Action.allow, risk_score=0)
    client._runner._engine._store.get_applicable.return_value = []
    return client


def recorded(client: Any) -> list[Any]:
    return [call.args[0] for call in client._runner.record.call_args_list]


def decorator(case: dict[str, Any], path: Path) -> list[Any]:
    client = framework_client(path, decorator_template=True)
    kind = case["input"]["kind"]
    if kind != "task.start":
        client.start_task(task_id="contract-task")
    def operation(
        model: str = "local-model", url: str = "https://example.test/record", resource_type: str = "file",
        channel: str = "local", recipient: str = "reader", name: str = "example-credential",
        provider: str = "local", temperature: float = 0.25,
    ) -> str:
        return "local"
    try:
        client.step(kind=kind, verb=case["input"].get("verb"))(operation)(**case["input"].get("kwargs", {}))
        return recorded(client)
    finally:
        import_module("kyvvu._task_context")._current_task_id.set(None)


def callbacks(case: dict[str, Any], path: Path, *, graph: bool = False) -> list[Any]:
    client = framework_client(path)
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    handler = handler_type(client)
    root, child = uuid4(), uuid4()
    handler.on_chain_start({"name": "workflow"}, {"input": "local"}, run_id=root)
    event = case["input"]["callback"]
    args = case["input"].get("args", [])
    try:
        if event == "on_interrupt":
            error = import_module("langgraph.errors").GraphInterrupt(())
            handler.on_chain_error(error, run_id=child, parent_run_id=root)
        elif event in {"on_chain_end", "on_chain_error"}:
            if event == "on_chain_error":
                args = [RuntimeError("local failure")]
            getattr(handler, event)(*args, run_id=root)
        elif "tool" in case["input"]:
            # A real tool, because only the tool's own metadata states its verb and kind.
            tool = import_module("langchain_core.tools").Tool(
                func=lambda value: "local", description="Local operation", **case["input"]["tool"],
            )
            manager = import_module("langchain_core.callbacks").CallbackManager([handler], parent_run_id=root)
            tool.invoke(args[0], config={"callbacks": manager})
        elif event != "on_chain_start":
            getattr(handler, event)(*args, run_id=child, parent_run_id=root, **case["input"].get("kwargs", {}))
        return recorded(client) + [call.args[0] for call in client._runner.evaluate.call_args_list]
    finally:
        for run in list(handler.pending_steps):
            if run in handler.pending_steps:
                handler.record_step(run, output={"status": "success"})
        import_module("kyvvu._task_context")._current_task_id.set(None)


def crewai(case: dict[str, Any], path: Path) -> list[Any]:
    client = framework_client(path)
    listener = import_module("kyvvu_crewai").KyvvuCrewAIListener(client)
    handlers: dict[str, Any] = {}
    def on(event_type: Any) -> Any:
        def register(callback: Any) -> Any:
            handlers[event_type.__name__] = callback
            return callback
        return register
    listener.setup_listeners(SimpleNamespace(on=on))
    start = SimpleNamespace(crew_name="workflow", inputs={"input": "local"}, event_id="contract-run")
    handlers["CrewKickoffStartedEvent"](None, start)
    event = case["input"]["callback"]
    call = SimpleNamespace(
        tool_name=case["context"]["name"], tool_input=case["context"].get("input", {"query": "local"}),
        llm="local-model", messages=[], crew=SimpleNamespace(),
    )
    try:
        if event == "native_gate":
            listener.gate("approval", decision="pass")
        elif event == "tool_usage_started":
            listener._before_tool_call(call)
            listener._after_tool_call(call)
        elif event == "llm_call_started":
            listener._before_llm_call(call)
            listener._after_llm_call(call)
        elif event == "crew_kickoff_failed":
            handlers["CrewKickoffFailedEvent"](None, SimpleNamespace(
                error="local failure", crew_name="workflow", source_fingerprint=None,
                event_id="failure", previous_event_id="contract-run"))
        elif event in {"crew_kickoff_completed", "on_message_out"}:
            handlers["CrewKickoffCompletedEvent"](None, SimpleNamespace(
                crew_name="workflow", output="local", event_id="completed", previous_event_id="contract-run"))
        return recorded(client) + [call.args[0] for call in client._runner.evaluate.call_args_list]
    finally:
        import_module("kyvvu._task_context")._current_task_id.set(None)


def claude(case: dict[str, Any], path: Path) -> list[Any]:
    mapper = import_module("kyvvu_claude.mapper")
    function = case["input"].get("function", "map_tool_to_behavior")
    arguments = {key: value for key, value in case["input"].items() if key != "function"}
    if "kind" in arguments:
        arguments["kind"] = import_module("kyvvu_engine").ActionKind(arguments["kind"])
    with (patch.object(mapper, "_TEMPLATE_PATH", path),
          patch.object(mapper, "_TEMPLATE_CACHE", {})):
        return [getattr(mapper, function)(
            **arguments, task_id="contract-task", seq=1, agent_id="offline-contract",
        )]


def acs(case: dict[str, Any], path: Path) -> list[Any]:
    hook = import_module("kyvvu_acs.acs.decider").Hook(
        method=case["input"]["method"], payload=case["input"]["payload"],
        session_id="contract-session", agent_id="offline-contract", request_id="contract-request",
        timestamp="2026-11-30T00:00:00+00:00",
    )
    mapping = import_module("kyvvu_acs.mapping")
    with patch.object(import_module("kyvvu_acs.mapping.mapper"), "TEMPLATE_PATH", path):
        template = mapping.load_acs_template()
    if case["input"]["method"] == "native_gate":
        return [import_module("kyvvu_acs.mapping.mapper").to_gate(
            hook, template, task_id="contract-task", seq=1, agent_id="offline-contract",
            request_id="contract-request", decision=case["input"]["decision"],
        )]
    return [mapping.to_behavior(hook, template, task_id="contract-task", seq=1)]


@contextmanager
def crewai_registrations() -> Iterator[None]:
    """Remove only event handlers and hooks installed by this replay scope."""
    bus = import_module("crewai.events.event_bus").crewai_event_bus
    hooks = import_module("crewai.hooks")
    registrations: list[tuple[Any, Any]] = []
    original_on = bus.on
    pairs = [
        (getattr(hooks, f"get_{phase}_{kind}_call_hooks"), getattr(hooks, f"unregister_{phase}_{kind}_call_hook"))
        for kind in ("tool", "llm") for phase in ("before", "after")
    ]
    original_hooks = [set(get()) for get, _ in pairs]
    def on(event: Any, *args: Any, **kwargs: Any) -> Any:
        decorate = original_on(event, *args, **kwargs)
        def register(handler: Any) -> Any:
            registrations.append((event, handler))
            return decorate(handler)
        return register
    try:
        with patch.object(bus, "on", on):
            yield
    finally:
        bus.flush(timeout=10)
        for event, handler in registrations:
            bus.off(event, handler)
        for (get, unregister), previous in zip(pairs, original_hooks, strict=True):
            for hook in get():
                if hook not in previous:
                    unregister(hook)
