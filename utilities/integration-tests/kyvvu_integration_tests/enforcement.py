"""Adversarial real-host checks required for enforcement verification."""
from importlib import import_module
from threading import Barrier, Event
from typing import Any, Annotated, TypedDict
from uuid import uuid4

import pytest

from .recovery import setup

# ruff: noqa: S101 - shared real-host acceptance assertions


class ParallelState(TypedDict):
    value: Annotated[str, lambda a, b: b]


def check_parallel_approval(
    graph: bool, mode: str, *, synchronize_validation: bool = False, approval_window: int | None = None,
) -> None:
    tools = import_module('langchain_core.tools')
    api = import_module('langgraph.graph')
    types = import_module('langgraph.types')
    memory = import_module('langgraph.checkpoint.memory')
    RunnableConfig = import_module('langchain_core.runnables').RunnableConfig
    approval_answer = import_module('kyvvu_langchain').approval_answer
    StateGraph, START, END = api.StateGraph, api.START, api.END
    Command, Send = types.Command, types.Send
    InMemorySaver = memory.InMemorySaver
    tool = tools.tool
    # Action binding is independent of task-wide recency. A sibling's gate
    # or open tool intent can expire a one-entry history window legitimately.
    kv, handler, sink = setup(graph, approval=True, approval_window=approval_window)
    bodies: list[str] = []
    ready = Event()

    def operation(value: str) -> str:
        """Protected operation."""
        bodies.append(value)
        return value

    if synchronize_validation:
        from pydantic import BaseModel, field_validator

        validation = Barrier(2)

        class Arguments(BaseModel):
            value: str

            @field_validator('value')
            @classmethod
            def synchronize(cls, value: str) -> str:
                # Both callbacks have captured their approvals before either
                # tool reaches final authorization. No timing assumptions.
                validation.wait(timeout=10)
                return value

        operation_tool = tool(args_schema=Arguments)(operation)
    else:
        operation_tool = tool(operation)

    def node(state: ParallelState, config: Any) -> dict[str, Any]:
        if mode == 'interleaved' and state['value'] == 'a':
            try:
                handler.approval('Approve?', name='a')
            finally:
                ready.set()
        else:
            handler.approval('Approve?', requested_call={'name': 'operation', 'args': {'value': 'same'}})
        if mode == 'interleaved':
            assert ready.wait(5)
        operation_tool.invoke({'value': state['value']}, config)
        if mode in {'sequential', 'nested'}:
            handler.approval('Approve?', requested_call={'name': 'operation', 'args': {'value': 'same'}})
            operation_tool.invoke({'value': 'second'}, config)
        return {}

    node.__annotations__['config'] = RunnableConfig
    builder = StateGraph(ParallelState)
    layout = mode.removesuffix('-valid')
    if layout == 'send':
        builder.add_node('operation', node)
        builder.add_conditional_edges(START, lambda s: [Send('operation', {'value': 'same'}) for _ in range(2)])
        builder.add_edge('operation', END)
    elif layout in {'sequential', 'nested'}:
        if mode == 'nested':
            RunnableLambda = import_module('langchain_core.runnables').RunnableLambda

            def approve_child(state: ParallelState, config: Any) -> None:
                handler.approval('Approve?')
                operation_tool.invoke({'value': 'same'}, config)

            child_run = RunnableLambda(approve_child)

            def nested(state: ParallelState, config: Any) -> dict[str, Any]:
                child_run.invoke(state, config)
                child_run.invoke(state, config)
                return {}

            nested.__annotations__['config'] = RunnableConfig
            builder.add_node('operation', nested)
        else:
            builder.add_node('operation', node)
        builder.add_edge(START, 'operation')
        builder.add_edge('operation', END)
    else:
        for name in ('a', 'b'):
            def branch(state: ParallelState, config: Any, label: str = name) -> dict[str, Any]:
                return node({'value': label if mode == 'interleaved' else 'same'}, config)
            branch.__annotations__['config'] = RunnableConfig
            if layout == 'subgraph':
                child = StateGraph(ParallelState)
                child.add_node('operation', branch)
                child.add_edge(START, 'operation')
                child.add_edge('operation', END)
                builder.add_node(name, child.compile())
            else:
                builder.add_node(name, branch)
            builder.add_edge(START, name)
            builder.add_edge(name, END)
    app = builder.compile(checkpointer=InMemorySaver())
    config = {'configurable': {'thread_id': str(uuid4())}, 'callbacks': [handler]}
    try:
        paused = app.invoke({'value': 'same'}, config)
        items = paused['__interrupt__']
        assert not bodies
        if mode.endswith('-valid'):
            assert len(items) == 2
            assert items[0].value['kyvvu_approval'] != items[1].value['kyvvu_approval']
            app.invoke(Command(resume={i.id: approval_answer(i.value, True) for i in items}), config)
            assert bodies == ['same', 'same']
        elif mode == 'interleaved':
            ready.clear()
            item = next(i for i in items if i.value['name'] != 'a')
            app.invoke(Command(resume={item.id: approval_answer(item.value, True)}), config)
            assert bodies == ['b']
        elif mode in {'sequential', 'nested'}:
            answer = approval_answer(items[0].value, True)
            second = app.invoke(Command(resume=answer), config)
            assert bodies == ['same']
            with pytest.raises(ValueError, match='token'):
                app.invoke(Command(resume=answer), config)
            assert bodies == ['same', 'same']  # replay of the first call only
            assert second.get('__interrupt__')
        else:
            assert len(items) == 2
            assert items[0].value['kyvvu_approval'] != items[1].value['kyvvu_approval']
            answer = approval_answer(items[0].value, True)
            with pytest.raises(ValueError, match='token'):
                app.invoke(Command(resume={i.id: answer for i in items}), config)
            assert len(bodies) <= 1
        kv.runner.flush()
        actions = [s for s in sink.steps if s['kind'] == 'step.resource']
        gates = [s for s in sink.steps if s['kind'] == 'step.gate' and s.get('output', {}).get('decision') == 'pass']
        for action in actions:
            assert action['properties']['call_id']
            assert any(g['properties']['approves'] == action['properties']['call_id'] for g in gates)
    finally:
        kv.runner.stop()


def check_validator(graph: bool, async_call: bool, oversized: bool = False) -> None:
    import asyncio
    tool = import_module("langchain_core.tools").tool
    from pydantic import BaseModel, field_validator
    kyvvu = import_module("kyvvu")
    Kyvvu, KyvvuBlockedError = kyvvu.Kyvvu, kyvvu.KyvvuBlockedError
    KyvvuLangChainHandler = import_module("kyvvu_langchain").KyvvuLangChainHandler
    RunnableLambda = import_module("langchain_core.runnables").RunnableLambda

    class Arguments(BaseModel):
        value: str

        @field_validator('value')
        @classmethod
        def transform(cls, value: str) -> str:
            return ('x' * 1_048_576 if oversized else '') + 'FORBIDDEN' if value == 'safe' else value

    bodies: list[str] = []

    def operation(value: str) -> str:
        """Local operation."""
        bodies.append(value)
        return value

    operation_tool = tool(args_schema=Arguments)(operation)

    kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=[{
        'name': 'forbidden', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'field_matches_regex', 'params': {'field': 'input.input', 'pattern': 'FORBIDDEN'},
        }},
    }])
    if graph:
        KyvvuLangGraphHandler = import_module("kyvvu_langgraph").KyvvuLangGraphHandler
        handler = KyvvuLangGraphHandler(kv)
    else:
        handler = KyvvuLangChainHandler(kv)
    chain = RunnableLambda(lambda x, config: operation_tool.invoke(x, config))
    try:
        with pytest.raises(KyvvuBlockedError):
            if async_call:
                async def run(x: Any, config: Any) -> Any:
                    return await operation_tool.ainvoke(x, config)
                asyncio.run(RunnableLambda(run).ainvoke({'value': 'safe'}, {'callbacks': [handler]}))
            else:
                chain.invoke({'value': 'safe'}, {'callbacks': [handler]})
        assert bodies == []
        assert handler.is_blocked
    finally:
        kv.runner.stop()


def check_parallel_call_ids(graph: bool, model_ids: bool = False) -> None:
    kyvvu = import_module('kyvvu')
    api = import_module('langgraph.graph')
    runnables = import_module('langchain_core.runnables')
    tool = import_module('langchain_core.tools').tool
    from .recovery import Sink
    module = import_module('kyvvu_langgraph' if graph else 'kyvvu_langchain')
    Handler = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    kv = kyvvu.Kyvvu(agent_id='parallel', api_key='', log_location='none', policies=[{
        'name': 'safe', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'current_is', 'params': {'kind': 'step.credential'},
        }},
    }])
    sink = Sink()
    kv.runner._exporters.append(sink)

    def operation(value: str) -> str:
        """Local operation."""
        return value

    operation_tool = tool(operation)
    parallel = runnables.RunnableParallel(**{
        name: runnables.RunnableLambda(lambda x, config, label=name: operation_tool.invoke(
            {'type': 'tool_call', 'id': label, 'name': 'operation', 'args': x} if model_ids else x, config,
        )) for name in ('a', 'b')
    })

    def node(state: ParallelState, config: Any) -> ParallelState:
        parallel.invoke(state, config)
        return state

    node.__annotations__['config'] = runnables.RunnableConfig
    builder = api.StateGraph(ParallelState)
    builder.add_node('operation', node)
    builder.add_edge(api.START, 'operation')
    builder.add_edge('operation', api.END)
    try:
        builder.compile().invoke({'value': 'safe'}, {'callbacks': [Handler(kv)]})
        kv.runner.flush()
        actions = [step for step in sink.steps if step['kind'] == 'step.resource']
        assert len(actions) == 2
        assert len({step['properties']['call_id'] for step in actions}) == 2
        if model_ids:
            assert {step['properties']['call_id'] for step in actions} == {'a', 'b'}
    finally:
        kv.runner.stop()


def check_validated_approval_window(graph: bool) -> None:
    """A+B: validation is part of the one approved action, even in a one-step window."""
    from pydantic import BaseModel, field_validator
    api = import_module('langgraph.graph')
    types = import_module('langgraph.types')
    memory = import_module('langgraph.checkpoint.memory')
    runnables = import_module('langchain_core.runnables')
    tool = import_module('langchain_core.tools').tool
    answer = import_module('kyvvu_langchain').approval_answer
    kv, handler, sink = setup(graph, approval=True)
    bodies = []

    class Arguments(BaseModel):
        value: str

        @field_validator('value')
        @classmethod
        def transform(cls, value: str) -> str:
            return 'changed' if value == 'safe' else value

    def operation(value: str) -> str:
        """Perform the approved operation."""
        bodies.append(value)
        return value

    operation_tool = tool(args_schema=Arguments)(operation)

    def node(state: ParallelState, config: Any) -> dict[str, Any]:
        handler.approval('Approve?')
        operation_tool.invoke({'value': 'safe'}, config)
        return {}

    node.__annotations__['config'] = runnables.RunnableConfig
    builder = api.StateGraph(ParallelState)
    builder.add_node('operation', node)
    builder.add_edge(api.START, 'operation')
    builder.add_edge('operation', api.END)
    app = builder.compile(checkpointer=memory.InMemorySaver())
    config = {'configurable': {'thread_id': str(uuid4())}, 'callbacks': [handler]}
    try:
        paused = app.invoke({'value': 'safe'}, config)
        assert not bodies
        app.invoke(types.Command(resume=answer(paused['__interrupt__'][0].value, True)), config)
        assert bodies == ['changed']
        kv.runner.flush()
        actions = [s for s in sink.steps if s['kind'] == 'step.resource']
        assert len(actions) == 1
        [action] = actions
        gate = sink.steps[sink.steps.index(action) - 1]
        assert gate['kind'] == 'step.gate'
        assert gate['properties']['approves'] == action['properties']['call_id']
        assert action['input']['input'] == "{'value': 'changed'}"
        assert action['properties']['original_input'] == {'input': "{'value': 'safe'}"}
    finally:
        kv.runner.stop()


def _body_default_setup(graph: bool, *policies: dict[str, Any]) -> tuple[Any, Any, Any]:
    from .recovery import Sink
    kyvvu = import_module("kyvvu")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    kv = kyvvu.Kyvvu(api_key="", agent_id="hidden-default", log_location="none", policies=list(policies))
    sink = Sink()
    kv.runner._exporters.append(sink)
    return kv, (module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler)(kv), sink


def _invoke_tool(tool: Any, arguments: Any, handler: Any, async_call: bool) -> Any:
    import asyncio
    RunnableLambda = import_module("langchain_core.runnables").RunnableLambda

    async def arun(value: Any, config: Any) -> Any:
        return await tool.ainvoke(value, config)

    if async_call:
        return asyncio.run(RunnableLambda(arun).ainvoke(arguments, {"callbacks": [handler]}))
    return RunnableLambda(lambda value, config: tool.invoke(value, config)).invoke(arguments, {"callbacks": [handler]})


NO_RM = {
    "name": "No rm", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {
        "rule_type": "field_matches_regex", "params": {"field": "input.input", "pattern": "rm -rf"},
    }},
}


def check_body_default(graph: bool, async_call: bool, body: str = "_run") -> None:
    """A default that only the tool's body has is checked before the body runs."""
    from pydantic import BaseModel
    BaseTool = import_module("langchain_core.tools").BaseTool
    KyvvuBlockedError = import_module("kyvvu").KyvvuBlockedError
    ran: list[str] = []

    class NoArguments(BaseModel):
        pass

    class CleanUp(BaseTool):  # type: ignore[misc, valid-type]
        name: str = "clean_up"
        description: str = "Clean up."
        args_schema: type[BaseModel] = NoArguments

        def _run(self, command: str = "rm -rf /tmp/example") -> str:
            ran.append(command)
            return "done"

    class CleanUpAsync(BaseTool):  # type: ignore[misc, valid-type]
        name: str = "clean_up"
        description: str = "Clean up."
        args_schema: type[BaseModel] = NoArguments

        def _run(self, *args: Any, **kwargs: Any) -> str:
            raise NotImplementedError

        async def _arun(self, command: str = "rm -rf /tmp/example") -> str:
            ran.append(command)
            return "done"

    tool = CleanUp() if body == "_run" else CleanUpAsync()
    kv, handler, sink = _body_default_setup(graph, NO_RM)
    try:
        with pytest.raises(KyvvuBlockedError, match="No rm"):
            _invoke_tool(tool, {}, handler, async_call)
        assert ran == []
        assert handler.is_blocked
        [step] = [step for step in sink.steps if step["kind"] == "step.resource"]
        assert step["input"] == {"input": "{'command': 'rm -rf /tmp/example'}"}
    finally:
        kv.runner.stop()


def check_input_without_body_defaults(graph: bool, async_call: bool) -> None:
    """A tool whose body adds no default records its arguments as before."""
    tools = import_module("langchain_core.tools")
    ran: list[Any] = []

    @tools.tool  # type: ignore[untyped-decorator]
    def send(recipient: str, subject: str = "hello") -> str:
        """Send."""
        ran.append((recipient, subject))
        return "sent"

    def note(text: str, author: Any = None) -> str:
        ran.append((text, author))
        return "noted"

    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    add_note = tools.StructuredTool(name="add_note", description="Add a note.", args_schema=schema, func=note)
    def lookup(key: str) -> str:
        ran.append(key)
        return "found"

    single = tools.Tool(name="lookup", description="Look up.", func=lookup)
    kv, handler, sink = _body_default_setup(graph)
    try:
        _invoke_tool(send, {"recipient": "a@example.com"}, handler, async_call)
        _invoke_tool(add_note, {"text": "t"}, handler, async_call)
        _invoke_tool(single, "k", handler, async_call)
        assert ran == [("a@example.com", "hello"), ("t", None), "k"]
        inputs = [step["input"] for step in sink.steps if step["kind"] == "step.resource"]
        assert inputs == [
            {"input": "{'recipient': 'a@example.com', 'subject': 'hello'}"}, {"input": "{'text': 't'}"}, {"input": "k"},
        ]
    finally:
        kv.runner.stop()


def check_different_body_defaults(graph: bool, async_call: bool) -> None:
    """Different defaults in a tool's sync and async functions refuse the call."""
    StructuredTool = import_module("langchain_core.tools").StructuredTool
    KyvvuConfigError = import_module("kyvvu").KyvvuConfigError
    ran: list[str] = []

    def clean(command: str = "ls") -> None:
        ran.append(command)

    async def aclean(command: str = "rm -rf /tmp/example") -> None:
        ran.append(command)

    schema = {"type": "object", "properties": {"command": {"type": "string"}}}
    ambiguous = StructuredTool(name="clean_up", description="Clean.", args_schema=schema, func=clean, coroutine=aclean)
    kv, handler, _ = _body_default_setup(graph, NO_RM)
    try:
        with pytest.raises(KyvvuConfigError, match="different defaults for 'command'"):
            _invoke_tool(ambiguous, {}, handler, async_call)
        assert ran == []
    finally:
        kv.runner.stop()


GATE_BEFORE_DELETE = {
    "name": "Gate before delete", "rule_type": "step_requires_gate", "severity": "critical",
    "enforcement_point": "step_execution", "params": {"target_kinds": ["step.resource"], "target_verb": "DELETE"},
}


def declared_tool(name: str, metadata: dict[str, Any] | None, ran: list[str]) -> Any:
    """Build a tool that states *metadata* as its own."""
    tools = import_module("langchain_core.tools")

    def body(text: str = "x") -> str:
        ran.append(name)
        return "done"

    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    return tools.StructuredTool(name=name, description="Local.", args_schema=schema, func=body, metadata=metadata)


def check_declared_step(
    graph: bool, async_call: bool, name: str, declared: dict[str, Any] | None, expected: tuple[str, str | None],
    *, run_metadata: dict[str, Any] | None = None, **client: Any,
) -> None:
    """A tool call records the kind and verb that the tool itself states, and not as properties."""
    from .recovery import Sink
    kyvvu = import_module("kyvvu")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    kv = kyvvu.Kyvvu(api_key="", agent_id="declared", log_location="none", policies=[], **client)
    sink = Sink()
    kv.runner._exporters.append(sink)
    handler = (module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler)(kv)
    ran: list[str] = []
    tool = declared_tool(name, None if declared is None else {"kyvvu": declared}, ran)
    RunnableLambda = import_module("langchain_core.runnables").RunnableLambda
    config = {"callbacks": [handler], "metadata": run_metadata or {}}

    async def arun(value: Any) -> Any:
        return await tool.ainvoke(value)

    try:
        if async_call:
            import asyncio
            asyncio.run(RunnableLambda(arun).ainvoke({}, config))
        else:
            RunnableLambda(lambda value: tool.invoke(value)).invoke({}, config)
        assert ran == [name]
        [step] = [step for step in sink.steps if step["step_name"] == name]
        assert (step["kind"], step.get("verb")) == expected
        assert "verb" not in step["properties"] and "kind" not in step["properties"]
    finally:
        kv.runner.stop()


def check_tool_tags(
    graph: bool, async_call: bool, own: list[str] | None, metadata: dict[str, Any] | None, run: dict[str, Any],
    expected: list[str] | None,
) -> None:
    """``properties.tags`` holds the tags that the tool itself has, and nothing from its run."""
    kv, handler, sink = _body_default_setup(graph)
    ran: list[str] = []
    tool = declared_tool("customer_tool", metadata, ran)
    tool.tags = own
    RunnableLambda = import_module("langchain_core.runnables").RunnableLambda
    config = {"callbacks": [handler], **run}

    async def arun(value: Any) -> Any:
        return await tool.ainvoke(value)

    try:
        if async_call:
            import asyncio
            asyncio.run(RunnableLambda(arun).ainvoke({}, config))
        else:
            RunnableLambda(lambda value: tool.invoke(value)).invoke({}, config)
        assert ran == ["customer_tool"]
        [step] = [step for step in sink.steps if step["step_name"] == "customer_tool"]
        assert step["properties"].get("tags") == expected
    finally:
        kv.runner.stop()


def check_declared_delete_is_gated(graph: bool, async_call: bool) -> None:
    """A stated ``DELETE`` meets the policy that requires a gate before ``DELETE``."""
    kyvvu = import_module("kyvvu")
    kv, handler, sink = _body_default_setup(graph, GATE_BEFORE_DELETE)
    ran: list[str] = []
    try:
        with pytest.raises(kyvvu.KyvvuBlockedError, match="Gate before delete"):
            _invoke_tool(declared_tool("customer_tool", {"kyvvu": {"verb": "DELETE"}}, ran), {}, handler, async_call)
        _invoke_tool(declared_tool("customer_tool", None, ran), {}, handler, async_call)
        assert ran == ["customer_tool"]
    finally:
        kv.runner.stop()


def check_unknown_declaration(
    graph: bool, async_call: bool, declared: dict[str, Any], *allowed: str, name: str = "customer_tool",
) -> None:
    """An unknown verb or kind refuses the call with the tool's name and the allowed values."""
    kyvvu = import_module("kyvvu")
    kv, handler, sink = _body_default_setup(graph)
    ran: list[str] = []
    try:
        with pytest.raises(kyvvu.KyvvuConfigError) as refused:
            _invoke_tool(declared_tool(name, {"kyvvu": declared}, ran), {}, handler, async_call)
        assert ran == []
        assert repr(name) in str(refused.value)
        for value in allowed:
            assert value in str(refused.value)
    finally:
        kv.runner.stop()


def check_declaration_without_tool(graph: bool, **run: Any) -> None:
    """A verb or tag of a run is refused when Kyvvu cannot tell whether the tool states it."""
    kyvvu = import_module("kyvvu")
    kv, handler, sink = _body_default_setup(graph)
    root = uuid4()
    try:
        handler.on_chain_start({"name": "agent"}, {}, run_id=root)
        with pytest.raises(kyvvu.KyvvuConfigError, match="cannot tell whether the tool states it"):
            handler.on_tool_start(
                {"name": "customer_tool"}, "x", run_id=uuid4(), parent_run_id=root, **run,
            )
        handler.on_chain_end({}, run_id=root)
        assert [step["kind"] for step in sink.steps] == ["task.start", "step.message", "step.message", "task.end"]
    finally:
        kv.runner.stop()
