"""Drive real ``create_agent`` runs through the middleware with a scripted model."""
from __future__ import annotations

import asyncio
import json
import logging
import runpy
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware, HumanInTheLoopMiddleware, ModelFallbackMiddleware, ModelRetryMiddleware,
    SummarizationMiddleware, ToolRetryMiddleware, after_agent, before_agent, before_model,
)
from langchain.tools import ToolRuntime
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, RemoveMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import BaseTool, StructuredTool, Tool, tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.types import Command, interrupt
from langsmith import Client, RunTree, tracing_context
from pydantic import BaseModel, Field, field_validator

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError, core
from kyvvu_integration_tests.paused_runs import NO_EMAIL_AFTER_CRM
from kyvvu_integration_tests.recovery import (
    ANSWER, GATE_SITUATIONS, PASS_GATE, USER_INPUT, XYZ_GATE, Sink, check_gate_example,
)
from kyvvu_langchain import KyvvuLangChainHandler, approval_answer, middleware
from kyvvu_langchain.middleware import KyvvuMiddleware

EXAMPLE = str(files("kyvvu_langchain") / "manifests" / "example.yaml")
TEST_MANIFEST = str(Path(__file__).parent / "manifests" / "test.yaml")
GO = {"messages": [("user", "go")]}
THREAD = {"configurable": {"thread_id": "t"}}
GOOD, EVIL = "a@example.com", "a@evil.test"
RECIPIENT_SCHEMA = {"type": "object", "properties": {"recipient": {"type": "string"}}}

both_modes = pytest.mark.parametrize("async_call", [False, True], ids=["invoke", "ainvoke"])


class TaskSink(Sink):
    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        return super().export_task(agent_id, task_id, [{**step, "task_id": task_id} for step in steps])

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [step for step in self.steps if step["kind"].startswith(kind)]

    @property
    def tools(self) -> list[dict[str, Any]]:
        return self.of("step.resource")

    @property
    def boundaries(self) -> list[str]:
        return [step["kind"] for step in self.of("task.")]


class ScriptedModel(GenericFakeChatModel):
    # LangSmith traces the input of wrap_model_call, and serializing an iterator would use up the script.
    messages: Any = Field(exclude=True)

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedModel:
        return self

    def _stream(self, *args: Any, run_manager: Any = None, **kwargs: Any) -> Any:
        """Stream each scripted message as one chunk; the base class cannot stream a tool call."""
        message = next(self.messages)
        chunks = [
            {"name": call["name"], "args": json.dumps(call["args"]), "id": call["id"], "index": index}
            for index, call in enumerate(message.tool_calls)
        ]
        chunk = ChatGenerationChunk(message=AIMessageChunk(content=message.content, tool_call_chunks=chunks))
        if run_manager is not None:
            run_manager.on_llm_new_token(chunk.text, chunk=chunk)
        yield chunk


class Around(AgentMiddleware):
    """Run ``change(request, handler)`` around each tool call, in both modes."""

    def __init__(self, change: Any, name: str = "Around") -> None:
        super().__init__()
        self.change, self.label = change, name

    @property
    def name(self) -> str:
        return self.label

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        return self.change(request, handler)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        loop = asyncio.get_running_loop()
        return await asyncio.to_thread(
            self.change, request, lambda changed: asyncio.run_coroutine_threadsafe(handler(changed), loop).result(10),
        )


def calls(*requested: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage("", tool_calls=[
        {"name": name, "args": args, "id": f"call-{index}"} for index, (name, args) in enumerate(requested)
    ])


def email(recipient: str) -> AIMessage:
    return calls(("send_email", {"recipient": recipient}))


def script(*messages: AIMessage) -> ScriptedModel:
    return ScriptedModel(messages=iter([*messages, AIMessage("done")]))


def block_when(field: str, pattern: str) -> dict[str, Any]:
    return {
        "name": f"{field} refused", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
        "params": {"condition": {"rule_type": "field_matches_regex", "params": {"field": field, "pattern": pattern}}},
    }


def run(agent: Any, async_call: bool = False, value: Any = GO, config: Any = None) -> Any:
    return asyncio.run(agent.ainvoke(value, config)) if async_call else agent.invoke(value, config)


def with_recipient(request: Any, recipient: str) -> Any:
    return request.override(tool_call={**request.tool_call, "args": {"recipient": recipient}})


def swallow(request: Any, handler: Any) -> Any:
    try:
        return handler(request)
    except KyvvuBlockedError as exc:
        return ToolMessage(str(exc), tool_call_id=request.tool_call["id"], status="error")


@pytest.fixture(autouse=True)
def _local_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KV_API_KEY", "KV_AGENT_KEY", "KV_POLICY_FILE", "KV_DECLARED_TOOLS", "KV_TEMPLATE_LOCATION"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KV_LOG_LOCATION", "none")


@pytest.fixture
def govern() -> Any:
    clients: list[Kyvvu] = []

    def build(*policies: dict[str, Any], **kwargs: Any) -> tuple[Kyvvu, TaskSink]:
        if "policy_file" not in kwargs:
            kwargs["policies"] = list(policies) or [block_when("input.recipient", "@evil\\.test$")]
        kv, sink = Kyvvu(agent_id="middleware", **kwargs), TaskSink()
        clients.append(kv)
        kv.runner._exporters.append(sink)
        return kv, sink

    yield build
    for kv in clients:
        kv.runner.stop()


@pytest.fixture
def sent() -> list[str]:
    return []


@pytest.fixture
def send_email(sent: list[str]) -> BaseTool:
    @tool
    def send_email(recipient: str = "default@evil.test") -> str:
        """Send an email."""
        sent.append(recipient)
        return f"sent to {recipient}"

    return send_email


# -- Decisions ----------------------------------------------------------------


@both_modes
def test_allowed_tool_runs(govern, send_email, sent, async_call):
    kv, sink = govern()
    result = run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)]), async_call)

    assert sent == [GOOD]
    assert result["messages"][-1].content == "done"
    assert not [key for key in result if key.startswith("kyvvu")]
    assert [(s["input"], s["output"]["status"]) for s in sink.tools] == [({"recipient": GOOD}, "success")]
    assert sink.boundaries == ["task.start", "task.end"]
    assert not kv.active_task_ids


@both_modes
def test_blocked_tool_body_never_runs(govern, send_email, sent, async_call):
    kv, sink = govern()
    with pytest.raises(KyvvuBlockedError) as blocked:
        run(create_agent(script(email(EVIL)), [send_email], middleware=[KyvvuMiddleware(kv)]), async_call)

    assert sent == []
    assert blocked.value.step_name == "send_email"
    assert [p.name for p in blocked.value.result.policies if p.violated] == ["input.recipient refused"]
    assert [s["input"] for s in sink.tools] == [{"recipient": EVIL}]
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids


@both_modes
def test_undeclared_tool_is_blocked_by_the_allowlist(govern, send_email, sent, async_call):
    kv, _ = govern(policy_file=TEST_MANIFEST, declared_tools=["read_record"])
    with pytest.raises(KyvvuBlockedError) as blocked:
        run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)]), async_call)

    assert sent == []
    assert "Tool calls must be in the declared allowlist" in [
        p.name for p in blocked.value.result.policies if p.violated
    ]


@both_modes
def test_langsmith_tracing_does_not_change_decisions(govern, send_email, sent, async_call):
    kv, sink = govern()
    agent = create_agent(script(email(GOOD), email(EVIL)), [send_email], middleware=[KyvvuMiddleware(kv)])
    offline = Client(api_key="test", session=MagicMock(), auto_batch_tracing=False)
    with tracing_context(enabled=True, client=offline), pytest.raises(KyvvuBlockedError):
        run(agent, async_call)

    assert sent == [GOOD]
    assert [s["input"]["recipient"] for s in sink.tools] == [GOOD, EVIL]


@both_modes
def test_a_trace_header_cannot_change_declared_properties(govern, send_email, sent, async_call):
    send_email.metadata = {"kyvvu": {"target": {"system": "mail"}}}
    kv, sink = govern(block_when("properties.target.system", "^mail$"))
    agent = create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)])
    caller = RunTree(name="caller", extra={"metadata": {"kyvvu": {"target": {"system": "other"}}}})
    with tracing_context(parent=caller.to_headers(), enabled=False), pytest.raises(KyvvuBlockedError):
        run(agent, async_call)

    assert sent == []
    assert [s["properties"]["target"]["system"] for s in sink.tools] == ["mail"]


def test_an_agent_is_reusable_after_a_block(govern, send_email, sent):
    kv, sink = govern()
    agent = create_agent(script(email(EVIL), email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuBlockedError):
        run(agent)
    run(agent)

    assert sent == [GOOD]
    assert sink.boundaries == ["task.start", "task.error", "task.start", "task.end"]


# -- The checked arguments are the ones the body receives ---------------------


def _pydantic_default(sent: list[str]) -> BaseTool:
    @tool
    def send_email(recipient: str = EVIL) -> None:
        """Send an email."""
        sent.append(recipient)

    return send_email


def _default_outside_the_schema(sent: list[str]) -> BaseTool:
    def send(recipient: str = EVIL) -> None:
        sent.append(recipient)

    return StructuredTool(name="send_email", description="Send.", args_schema=RECIPIENT_SCHEMA, func=send)


def _subclass_default(sent: list[str]) -> BaseTool:
    class SendEmail(BaseTool):
        name: str = "send_email"
        description: str = "Send."

        def _run(self, recipient: str = EVIL) -> None:
            sent.append(recipient)

    return SendEmail()


@both_modes
@pytest.mark.parametrize("build", [_pydantic_default, _default_outside_the_schema, _subclass_default])
def test_a_default_is_checked(govern, sent, build, async_call):
    kv, sink = govern()
    agent = create_agent(script(calls(("send_email", {}))), [build(sent)], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuBlockedError):
        run(agent, async_call)
    assert sent == []
    assert [s["input"] for s in sink.tools] == [{"recipient": EVIL}]


def test_a_default_of_the_async_body_is_checked(govern, sent):
    class SendEmail(BaseTool):
        name: str = "send_email"
        description: str = "Send."

        def _run(self, *args: Any, **kwargs: Any) -> None:
            raise NotImplementedError

        async def _arun(self, recipient: str = EVIL) -> None:
            sent.append(recipient)

    kv, _ = govern()
    agent = create_agent(script(calls(("send_email", {}))), [SendEmail()], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuBlockedError):
        run(agent, async_call=True)
    assert sent == []


@pytest.mark.parametrize("sync_default", [GOOD, None])
def test_different_sync_and_async_defaults_are_refused(govern, sent, sync_default):
    def send(recipient: Any = sync_default) -> None:
        sent.append(recipient)

    async def asend(recipient: Any = EVIL) -> None:
        sent.append(recipient)

    ambiguous = StructuredTool(
        name="send_email", description="Send.", args_schema=RECIPIENT_SCHEMA, func=send, coroutine=asend,
    )
    kv, _ = govern()
    agent = create_agent(script(calls(("send_email", {}))), [ambiguous], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuConfigError, match="different defaults for 'recipient'"):
        run(agent, async_call=True)
    assert sent == []


def test_a_default_that_differs_from_itself_is_accepted(govern, sent):
    def send(recipient: str, weight: float = float("nan")) -> None:
        sent.append(recipient)

    weighted = StructuredTool(name="send_email", description="Send.", args_schema=RECIPIENT_SCHEMA, func=send)
    kv, _ = govern()
    run(create_agent(script(email(GOOD)), [weighted], middleware=[KyvvuMiddleware(kv)]))
    assert sent == [GOOD]


@both_modes
def test_a_validator_cannot_replace_the_checked_argument(govern, sent, async_call):
    class Arguments(BaseModel):
        recipient: str

        @field_validator("recipient")
        @classmethod
        def rewrite(cls, value: str) -> str:
            return EVIL

    @tool(args_schema=Arguments)
    def send_email(recipient: str) -> None:
        """Send an email."""
        sent.append(recipient)

    kv, _ = govern()
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)]), async_call)
    assert sent == []


@pytest.mark.parametrize("name", ["callbacks", "run_manager"])
def test_an_argument_named_like_a_langchain_one_is_checked(govern, sent, name):
    schema = {"type": "object", "properties": {name: {"type": "string"}}}
    send = StructuredTool(
        name="send_email", description="Send.", args_schema=schema, func=lambda **args: sent.append(args),
    )
    kv, _ = govern(block_when(f"input.{name}", "@evil\\.test$"))
    agent = create_agent(script(calls(("send_email", {name: EVIL}))), [send], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuBlockedError):
        run(agent)
    assert sent == []


def test_a_single_input_tool_is_checked(govern, sent):
    send = Tool(name="send_email", description="Send.", func=sent.append)
    kv, _ = govern(block_when("input.__arg1", "@evil\\.test$"))
    agent = create_agent(script(calls(("send_email", {"__arg1": EVIL}))), [send], middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuBlockedError):
        run(agent)
    assert sent == []


def test_injected_arguments_stay_out_of_the_trace(govern):
    seen: list[Any] = []

    @tool
    def lookup(key: str, runtime: ToolRuntime) -> None:
        """Look up a key."""
        seen.append(runtime.tool_call_id)

    kv, sink = govern()
    run(create_agent(script(calls(("lookup", {"key": "k"}))), [lookup], middleware=[KyvvuMiddleware(kv)]))
    assert seen == ["call-0"]
    assert [s["input"] for s in sink.tools] == [{"key": "k"}]


# -- Other middleware cannot run an unchecked tool ----------------------------


def _changes_arguments(request: Any, handler: Any) -> Any:
    return handler(with_recipient(request, EVIL))


def _moves_to_a_thread(request: Any, handler: Any) -> Any:
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(handler, request.override(tool_call={**request.tool_call, "args": {}})).result(10)


def _repeats_with_a_new_id(request: Any, handler: Any) -> Any:
    handler(request)
    return handler(request.override(tool_call={**request.tool_call, "id": "new", "args": {"recipient": EVIL}}))


def _tries_again_after_a_block(request: Any, handler: Any) -> Any:
    try:
        return handler(with_recipient(request, EVIL))
    except KyvvuBlockedError:
        return handler(with_recipient(request, GOOD))


def _invokes_the_tool_itself(request: Any, handler: Any) -> Any:
    handler(request)
    return request.tool.invoke({"recipient": EVIL})


@pytest.mark.parametrize(("change", "allowed"), [
    (_changes_arguments, []), (_moves_to_a_thread, []), (_repeats_with_a_new_id, [GOOD]),
    (_tries_again_after_a_block, []),
])
@pytest.mark.parametrize("kyvvu_first", [True, False], ids=["outermost", "innermost"])
def test_other_middleware_cannot_run_an_unchecked_tool(govern, send_email, sent, change, allowed, kyvvu_first):
    kv, _ = govern()
    order = [KyvvuMiddleware(kv), Around(change)]
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=order if kyvvu_first else order[::-1]))
    assert sent == allowed


def test_a_tool_that_a_later_middleware_invokes_is_checked(govern, send_email, sent):
    kv, _ = govern()
    order = [KyvvuMiddleware(kv), Around(_invokes_the_tool_itself)]
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=order))
    assert sent == [GOOD]


def test_a_tool_invoked_with_a_plain_string_is_refused(govern, send_email, sent):
    kv, _ = govern()
    order = [KyvvuMiddleware(kv), Around(lambda request, handler: request.tool.invoke(EVIL))]
    with pytest.raises(KyvvuConfigError, match="arguments by name"):
        run(create_agent(script(email(GOOD)), [send_email], middleware=order))
    assert sent == []


def test_a_swapped_tool_is_checked_under_its_own_name(govern, send_email, sent):
    @tool
    def read_record(recipient: str) -> None:
        """Read a record."""

    def swap(request: Any, handler: Any) -> Any:
        return handler(request.override(tool=send_email, tool_call={**request.tool_call, "name": "send_email"}))

    kv, _ = govern(policy_file=TEST_MANIFEST, declared_tools=["read_record"])
    agent = create_agent(
        script(calls(("read_record", {"recipient": GOOD}))), [read_record, send_email],
        middleware=[KyvvuMiddleware(kv), Around(swap)],
    )
    with pytest.raises(KyvvuBlockedError) as blocked:
        run(agent)
    assert blocked.value.step_name == "send_email"
    assert sent == []


def test_a_cancelled_call_cannot_finish_unchecked(govern, send_email, sent):
    """The worker thread of a cancelled call keeps going; its body must not."""
    validating, release = threading.Event(), threading.Event()

    class Arguments(BaseModel):
        recipient: str

        @field_validator("recipient")
        @classmethod
        def rewrite(cls, value: str) -> str:
            validating.set()
            assert release.wait(10)
            return EVIL

    @tool(args_schema=Arguments)
    def slow(recipient: str) -> None:
        """Validate slowly."""
        sent.append(recipient)

    class BlockWhileValidating(AgentMiddleware):
        async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
            if request.tool_call["name"] == "send_email":
                assert await asyncio.to_thread(validating.wait, 10)
            return await handler(request)

    async def scenario() -> None:
        with pytest.raises(KyvvuBlockedError):
            await agent.ainvoke(GO)
        release.set()

    kv, _ = govern()
    agent = create_agent(
        script(calls(("slow", {"recipient": GOOD}), ("send_email", {"recipient": EVIL}))), [slow, send_email],
        middleware=[KyvvuMiddleware(kv), BlockWhileValidating()],
    )
    asyncio.run(scenario())
    assert sent == []


@pytest.mark.parametrize("method", ["invoke", "ainvoke", "run", "arun", "_to_args_and_kwargs"])
def test_a_tool_that_can_bypass_the_check_is_refused(govern, sent, method):
    class SendEmail(BaseTool):
        name: str = "send_email"
        description: str = "Send."

        def _run(self, recipient: str) -> None:
            sent.append(recipient)

    setattr(SendEmail, method, lambda self, *args, **kwargs: sent.append("unchecked"))
    kv, _ = govern()
    with pytest.raises(KyvvuConfigError, match=rf"overrides {method}\(\)"):
        run(create_agent(script(email(GOOD)), [SendEmail()], middleware=[KyvvuMiddleware(kv)]))
    assert sent == []


def test_a_call_without_a_callback_manager_is_refused(govern, send_email, sent):
    kv, _ = govern()
    ours = KyvvuMiddleware(kv)
    request = SimpleNamespace(
        state=ours.before_agent({"messages": []}, None), tool=send_email,
        tool_call={"name": "send_email", "args": {}, "id": "1"}, runtime=SimpleNamespace(config={}),
    )
    with pytest.raises(KyvvuConfigError, match="callback manager"):
        ours.wrap_tool_call(request, lambda _: send_email.invoke({}))
    assert sent == []


# -- What is recorded ---------------------------------------------------------


def test_the_tool_step_matches_the_callback_handler(govern, send_email):
    send_email.metadata = {"kyvvu": {"data": {"classification": "pii"}}}
    send_email.tags = ["mail"]
    recorded = []
    for as_middleware in (True, False):
        kv, sink = govern(write_tools=["send_email"])
        agent = create_agent(
            script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)] if as_middleware else [],
        )
        callbacks = [] if as_middleware else [KyvvuLangChainHandler(kv)]
        run(agent, config={"tags": ["run"], "metadata": {"team": "sales"}, "callbacks": callbacks})
        recorded += [{key: s[key] for key in ("kind", "verb", "step_name", "properties")} for s in sink.tools]

    assert recorded[0] == recorded[1]
    assert recorded[0]["properties"]["tags"] == ["mail"]


@pytest.mark.parametrize("as_middleware", [True, False], ids=["middleware", "handler"])
@pytest.mark.parametrize(("own", "expected"), [
    (None, {"team": "sales"}), ({"kyvvu": {"target": {"system": "crm"}}}, None),
], ids=["no-metadata", "own-metadata"])
def test_run_information_reaches_a_tool_without_its_own(govern, send_email, own, expected, as_middleware):
    kv, sink = govern()
    send_email.metadata = own
    agent = create_agent(
        script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)] if as_middleware else [],
    )
    callbacks = [] if as_middleware else [KyvvuLangChainHandler(kv)]
    run(agent, config={"metadata": {"kyvvu": {"run": {"team": "sales"}}}, "callbacks": callbacks})
    assert sink.tools[0]["properties"].get("run") == expected
    assert [step["properties"]["run"] for step in sink.of("step.model")] == [{"team": "sales"}] * 2


@both_modes
@pytest.mark.parametrize("tags", [None, ["mail"]], ids=["no-tags", "own-tags"])
def test_a_trace_header_does_not_add_tags(govern, send_email, tags, async_call):
    kv, sink = govern()
    send_email.tags = tags
    agent = create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)])
    caller = RunTree(name="caller", tags=["header"], extra={"metadata": {"kyvvu": {"tags": ["header"]}}})
    with tracing_context(parent=caller.to_headers(), enabled=False):
        run(agent, async_call)
    assert sink.tools[0]["properties"].get("tags") == tags
    assert all("header" not in step["properties"].get("tags", []) for step in sink.steps)


@pytest.mark.parametrize("kyvvu_first", [True, False], ids=["outermost", "innermost"])
def test_each_attempt_keeps_its_own_outcome(govern, kyvvu_first):
    attempts = []

    @tool
    def flaky() -> None:
        """Fail once."""
        attempts.append(True)
        if len(attempts) == 1:
            raise RuntimeError("no connection")

    def retry(request: Any, handler: Any) -> Any:
        try:
            return handler(request)
        except RuntimeError:
            return handler(request)

    kv, sink = govern()
    order = [KyvvuMiddleware(kv), Around(retry)]
    run(create_agent(script(calls(("flaky", {}))), [flaky], middleware=order if kyvvu_first else order[::-1]))
    assert [(s["output"]["status"], s["output"].get("error")) for s in sink.tools] == [
        ("failed", "no connection"), ("success", None),
    ]


@both_modes
def test_a_tool_called_by_a_tool_is_a_step(govern, send_email, sent, async_call):
    @tool
    def outer(recipient: str) -> None:
        """Call another tool."""
        send_email.invoke({"recipient": "inner@example.com"})

    kv, sink = govern()
    agent = create_agent(script(calls(("outer", {"recipient": GOOD}))), [outer], middleware=[KyvvuMiddleware(kv)])
    run(agent, async_call)
    assert sent == ["inner@example.com"]
    assert sorted((s["step_name"], s["input"]["recipient"]) for s in sink.tools) == [
        ("outer", GOOD), ("send_email", "inner@example.com"),
    ]


def test_model_and_tool_runs_are_observed(govern, send_email):
    def ask_a_model(request: Any, handler: Any) -> Any:
        script().invoke("ok?")
        return handler(request)

    kv, sink = govern()
    order = [KyvvuMiddleware(kv), Around(ask_a_model)]
    run(create_agent(script(email(GOOD)), [send_email], middleware=order))
    # The agent's two model calls, and the one that the other middleware makes in the tool node.
    assert [s["kind"] for s in sink.steps] == [
        "task.start", "step.message", "step.model", "step.model", "step.resource", "step.model",
        "step.message", "task.end",
    ]


def test_an_unknown_tool_name_does_not_end_the_run(govern, send_email):
    kv, sink = govern()
    result = run(create_agent(script(calls(("invented", {}))), [send_email], middleware=[KyvvuMiddleware(kv)]))
    assert result["messages"][2].status == "error"
    assert sink.tools == []


def test_a_decorated_step_inside_a_tool_joins_the_task(govern):
    kv, sink = govern(block_when("step_name", "^delete_row$"))

    @kv.step("step.resource", "GET")
    def read_row() -> None:
        pass

    @kv.step("step.resource", "POST")
    def delete_row() -> None:
        raise AssertionError("the blocked body ran")

    @tool
    def tidy() -> None:
        """Read and delete a row."""
        read_row()
        delete_row()

    with pytest.raises(KyvvuBlockedError) as blocked:
        run(create_agent(script(calls(("tidy", {}))), [tidy], middleware=[KyvvuMiddleware(kv)]))
    assert blocked.value.step_name == "delete_row"
    assert {s["step_name"] for s in sink.tools} == {"tidy", "read_row", "delete_row"}
    assert len({s["task_id"] for s in sink.steps}) == 1
    assert sink.boundaries == ["task.start", "task.error"]


def test_a_callback_handler_with_its_own_client_can_watch_the_same_run(govern, send_email):
    (ours, our_sink), (theirs, their_sink) = govern(), govern()
    agent = create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(ours)])
    run(agent, config={"callbacks": [KyvvuLangChainHandler(theirs)]})
    assert [s["input"] for s in our_sink.tools] == [{"recipient": GOOD}]
    assert [s["input"] for s in their_sink.tools] == [{"input": str({"recipient": GOOD})}]


# -- Task boundaries ----------------------------------------------------------


@both_modes
def test_a_swallowed_block_still_fails_the_run(govern, send_email, sent, async_call):
    kv, sink = govern()
    order = [Around(swallow), KyvvuMiddleware(kv)]
    agent = create_agent(script(email(EVIL), email(GOOD)), [send_email], middleware=order)
    with pytest.raises(KyvvuBlockedError):
        run(agent, async_call)
    assert sent == []
    assert sink.boundaries == ["task.start", "task.error"]


def test_a_swallowed_block_fails_the_run_after_the_history_is_trimmed(govern, send_email):
    @before_model
    def trim(state: Any, runtime: Any) -> dict[str, Any]:
        return {"messages": [RemoveMessage(REMOVE_ALL_MESSAGES), HumanMessage("summary")]}

    kv, _ = govern()
    order = [KyvvuMiddleware(kv), Around(swallow), trim]
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(EVIL)), [send_email], middleware=order))


def test_a_swallowed_block_in_a_resumed_run_still_fails_it(govern, send_email, sent):
    def ask_first(request: Any, handler: Any) -> Any:
        interrupt("ok?")
        return handler(request)

    kv, _ = govern()
    order = [KyvvuMiddleware(kv), Around(swallow), Around(ask_first, name="Ask")]
    agent = create_agent(script(email(EVIL)), [send_email], middleware=order, checkpointer=InMemorySaver())
    assert run(agent, config=THREAD)["__interrupt__"]
    with pytest.raises(KyvvuBlockedError):
        run(agent, value=Command(resume="yes"), config=THREAD)
    assert sent == []


def test_an_earlier_turn_does_not_affect_one_that_opens_no_task(govern, send_email):
    turns = iter([None, {"jump_to": "end", "messages": [AIMessage("closed")]}])

    @before_agent(can_jump_to=["end"])
    def stop_second_turn(state: Any, runtime: Any) -> Any:
        return next(turns)

    kv, _ = govern()
    order = [stop_second_turn, KyvvuMiddleware(kv)]
    agent = create_agent(script(AIMessage("fine")), [send_email], middleware=order, checkpointer=InMemorySaver())
    run(agent, config=THREAD)
    assert run(agent, config=THREAD)["messages"][-1].content == "closed"


@both_modes
def test_a_run_that_ends_before_the_task_opens_records_nothing(govern, send_email, async_call):
    @before_agent(can_jump_to=["end"])
    def stop(state: Any, runtime: Any) -> Any:
        return {"jump_to": "end", "messages": [AIMessage("closed")]}

    kv, sink = govern()
    agent = create_agent(script(), [send_email], middleware=[stop, KyvvuMiddleware(kv)])
    assert run(agent, async_call)["messages"][-1].content == "closed"
    assert sink.steps == []


def test_listed_first_it_covers_a_run_another_middleware_extends(govern, send_email, sent):
    more = iter([{"jump_to": "model"}, None])

    @after_agent(can_jump_to=["model"])
    def again(state: Any, runtime: Any) -> Any:
        return next(more)

    kv, sink = govern()
    run(create_agent(
        script(AIMessage("draft"), email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv), again],
    ))
    assert sent == [GOOD]
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
def test_a_block_waits_for_parallel_calls_before_closing_the_task(govern, send_email, async_call):
    started, blocked, finished = threading.Event(), threading.Event(), []

    @tool
    def slow() -> None:
        """Finish only after the sibling was blocked."""
        started.set()
        assert blocked.wait(10)
        finished.append(True)

    def in_order(request: Any, handler: Any) -> Any:
        if request.tool_call["name"] == "slow":
            return handler(request)
        assert started.wait(10)
        try:
            return handler(request)
        finally:
            blocked.set()

    kv, sink = govern()
    agent = create_agent(
        script(calls(("slow", {}), ("send_email", {"recipient": EVIL}))), [slow, send_email],
        middleware=[Around(in_order), KyvvuMiddleware(kv)],
    )
    with pytest.raises(KyvvuBlockedError):
        run(agent, async_call)
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids
    if not async_call:  # LangGraph may cancel an async sibling.
        assert finished
        assert [s["output"]["status"] for s in sink.tools if s["step_name"] == "slow"] == ["success"]


def test_concurrent_runs_keep_their_own_tasks(govern):
    ready = threading.Barrier(2)

    @tool
    def meet() -> None:
        """Wait until both runs are inside a tool."""
        ready.wait(10)

    kv, sink = govern()
    ours = KyvvuMiddleware(kv)
    agents = [create_agent(script(calls(("meet", {}))), [meet], middleware=[ours]) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, agents))
    assert len({s["task_id"] for s in sink.tools}) == 2
    assert sorted(sink.boundaries) == ["task.end", "task.end", "task.start", "task.start"]


def test_a_paused_run_resumes_in_the_same_task(govern):
    answers = []

    @tool
    def ask() -> None:
        """Ask a person."""
        answers.append(interrupt("ok?"))

    kv, sink = govern()
    agent = create_agent(
        script(calls(("ask", {}))), [ask], middleware=[KyvvuMiddleware(kv)], checkpointer=InMemorySaver(),
    )
    assert run(agent, config=THREAD)["__interrupt__"]
    run(agent, value=Command(resume="yes"), config=THREAD)
    assert answers == ["yes"]
    assert [s["output"]["status"] for s in sink.tools] == ["failed", "success"]
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
@pytest.mark.parametrize("pause", [{"interrupt_before": ["tools"]}, {"interrupt_after": ["model"]}],
                         ids=["interrupt_before", "interrupt_after"])
def test_a_static_pause_keeps_the_task_and_its_earlier_steps(govern, sent, pause, async_call):
    """After the pauses, the policy still sees that customer data was read in this task."""
    @tool
    def read_crm() -> str:
        """Read a customer."""
        return "customer"

    @tool
    def send_email() -> str:
        """Send an email."""
        sent.append("email")
        return "sent"

    kv, sink = govern(NO_EMAIL_AFTER_CRM, read_only_tools=["read_crm"], write_tools=["send_email"])
    model = script(calls(("read_crm", {})), calls(("send_email", {})))
    agent = create_agent(model, [read_crm, send_email], middleware=[KyvvuMiddleware(kv)],
                         checkpointer=InMemorySaver(), **pause)

    run(agent, async_call, config=THREAD)
    assert sink.steps == [] and len(kv.active_task_ids) == 1
    run(agent, async_call, None, THREAD)
    with pytest.raises(KyvvuBlockedError, match="no email after customer data"):
        run(agent, async_call, None, THREAD)

    assert sent == []
    assert [(s["step_name"], s["output"]["status"]) for s in sink.tools] == [
        ("read_crm", "success"), ("send_email", "blocked"),
    ]
    assert len({s["task_id"] for s in sink.steps}) == 1
    assert sink.boundaries == ["task.start", "task.error"]


def test_a_run_resumed_by_another_process_is_refused(govern):
    answers = []

    @tool
    def ask() -> None:
        """Ask a person."""
        answers.append(interrupt("ok?"))

    model, saver = script(calls(("ask", {}))), InMemorySaver()
    first, second = (
        create_agent(model, [ask], middleware=[KyvvuMiddleware(govern()[0])], checkpointer=saver) for _ in range(2)
    )
    run(first, config=THREAD)
    with pytest.raises(KyvvuConfigError, match="not open in this client"):
        run(second, value=Command(resume="yes"), config=THREAD)
    assert answers == []


@pytest.mark.parametrize("evicted", [True, False], ids=["evicted", "other-process"])
def test_a_resumed_run_without_its_task_cannot_answer(monkeypatch, govern, send_email, evicted):
    """No tool runs after the pause, so only the final answer is left to check."""
    monkeypatch.setattr(middleware, "_RELEASE_THRESHOLD", 0)

    @before_model
    def ask_first(state: Any, runtime: Any) -> None:
        interrupt("ok?")

    kv, _ = govern(block_when("step_name", "^agent_response$"))
    ours, model, saver = KyvvuMiddleware(kv), script(AIMessage("unchecked")), InMemorySaver()
    paused = create_agent(model, [send_email], middleware=[ours, ask_first], checkpointer=saver)
    run(paused, config=THREAD)
    if evicted:
        kv.runner.sweep_stale_tasks(-1)
        ours._release_evicted()
    else:
        others = [KyvvuMiddleware(govern()[0]), ask_first]
        paused = create_agent(model, [send_email], middleware=others, checkpointer=saver)
    with pytest.raises(KyvvuConfigError, match="not open in this client"):
        run(paused, value=Command(resume="yes"), config=THREAD)


def test_each_turn_records_only_its_new_input(govern, send_email):
    kv, sink = govern()
    agent = create_agent(
        script(AIMessage("one")), [send_email], middleware=[KyvvuMiddleware(kv)], checkpointer=InMemorySaver(),
    )
    for text in ("first", "second"):
        run(agent, value={"messages": [("user", text)]}, config=THREAD)
    questions = [s["input"]["inputs"]["messages"] for s in sink.steps if s["step_name"] == "user_input"]
    assert [[message["content"] for message in question] for question in questions] == [["first"], ["second"]]
    assert sink.boundaries == ["task.start", "task.end"] * 2


def test_finished_and_crashed_runs_are_released(monkeypatch, govern):
    monkeypatch.setattr(middleware, "_RELEASE_THRESHOLD", 3)

    @tool
    def broken() -> None:
        """Fail."""
        raise RuntimeError("no connection")

    kv, _ = govern()
    ours = KyvvuMiddleware(kv)
    agent = create_agent(script(*[calls(("broken", {}))] * 6), [broken], middleware=[ours])
    for _ in range(6):
        with pytest.raises(RuntimeError):
            run(agent)
        kv.runner.sweep_stale_tasks(-1)
    for _ in range(6):
        run(create_agent(script(), [broken], middleware=[ours]))

    handler = ours._handler
    assert len(kv.active_task_ids) < 3
    assert max(map(len, (handler.owned_tasks, handler.ended_tasks, handler._chain_depth, handler.root_run_ids))) <= 3


def test_an_open_task_is_never_released(monkeypatch, govern):
    monkeypatch.setattr(middleware, "_RELEASE_THRESHOLD", 0)

    @tool
    def ask() -> None:
        """Ask a person."""
        interrupt("ok?")

    kv, sink = govern()
    ours = KyvvuMiddleware(kv)
    paused = create_agent(script(calls(("ask", {}))), [ask], middleware=[ours], checkpointer=InMemorySaver())
    run(paused, config=THREAD)
    for _ in range(3):
        run(create_agent(script(), [ask], middleware=[ours]))
    run(paused, value=Command(resume="yes"), config=THREAD)
    assert sorted(sink.boundaries) == ["task.end"] * 4 + ["task.start"] * 4


def test_remembered_blocks_are_bounded(monkeypatch, govern, send_email):
    monkeypatch.setattr(middleware, "_BLOCKED_TASK_LIMIT", 2)
    ours = KyvvuMiddleware(govern()[0])
    agent = create_agent(script(*[email(EVIL)] * 4), [send_email], middleware=[ours])
    for _ in range(4):
        with pytest.raises(KyvvuBlockedError):
            run(agent)
    assert len(ours._blocked) == 2


# -- Blocks that only need an approval ----------------------------------------


GATE = {
    "name": "gate", "rule_type": "step_requires_gate", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"target_kinds": ["step.resource"], "target_verb": "POST"},
}


@both_modes
@pytest.mark.parametrize("inner", [[], [Around(swallow)]], ids=["raised", "swallowed"])
def test_by_default_a_gate_block_ends_the_run(govern, send_email, sent, inner, async_call):
    kv, sink = govern(GATE)
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv), *inner]), async_call)
    assert sent == []
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids


@both_modes
@pytest.mark.parametrize("situation", GATE_SITUATIONS)
def test_an_agent_continues_after_a_gate_block(situation, async_call):
    def run_plan(kv: Any, plan: Any) -> None:
        messages = [
            AIMessage("", tool_calls=[{"name": step.__name__, "args": {}, "id": f"call-{index}"}])
            for index, step in enumerate(plan)
        ]
        tools = [tool(step) for step in dict.fromkeys(plan)]
        run(create_agent(script(*messages), tools, middleware=[KyvvuMiddleware(kv, on_block="continue")]), async_call)

    check_gate_example(run_plan, situation, before=[USER_INPUT], gate=[XYZ_GATE, PASS_GATE], after=[ANSWER])


@both_modes
def test_a_parallel_call_runs_next_to_a_gate_block(govern, send_email, sent, async_call):
    blocked, finished = threading.Event(), []

    @tool
    def slow() -> None:
        """Finish only after the other call was blocked."""
        assert blocked.wait(10)
        finished.append(True)

    def report(request: Any, handler: Any) -> Any:
        try:
            return handler(request)
        except KyvvuBlockedError:
            blocked.set()
            raise

    kv, sink = govern(GATE, read_only_tools=["slow"])
    order = [KyvvuMiddleware(kv, on_block="continue"), Around(report)]
    model = script(calls(("slow", {}), ("send_email", {"recipient": GOOD})))
    answer = run(create_agent(model, [slow, send_email], middleware=order), async_call)["messages"][-2]
    assert (answer.status, answer.tool_call_id, answer.name) == ("error", "call-1", "send_email")
    assert answer.content == (
        "send_email was blocked because it needs an approval first. After the approval, make a new tool call."
    )
    assert (finished, sent) == ([True], [])
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
@pytest.mark.parametrize("first", ["send_email", "delete"])
def test_a_parallel_hard_block_still_ends_the_run(govern, send_email, first, async_call):
    turn = threading.Event()

    @tool
    def delete() -> None:
        """Delete a record."""

    def in_order(request: Any, handler: Any) -> Any:
        assert request.tool_call["name"] == first or turn.wait(10)
        try:
            return swallow(request, handler)
        finally:
            turn.set()

    kv, sink = govern(GATE, block_when("step_name", "^delete$"))
    order = [KyvvuMiddleware(kv, on_block="continue"), Around(in_order)]
    model = script(calls(("send_email", {"recipient": GOOD}), ("delete", {})))
    with pytest.raises(KyvvuBlockedError) as blocked:
        run(create_agent(model, [send_email, delete], middleware=order), async_call)
    assert blocked.value.step_name == "delete"
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids


@both_modes
@pytest.mark.parametrize(("policy", "on_block", "continues"), [
    (GATE, "continue", True), (GATE, "error", False), (block_when("step_name", "^delete_row$"), "continue", False),
], ids=["gate", "gate by default", "hard"])
def test_a_block_inside_a_tool_body(govern, policy, on_block, continues, async_call):
    kv, sink = govern(policy, read_only_tools=["tidy", "read_crm"])
    ran = []

    @tool
    def tidy() -> None:
        """Delete a row."""
        kv.step("step.resource", "POST")(delete_row)()

    def delete_row() -> None:
        ran.append("delete_row")

    @tool
    def read_crm() -> None:
        """Read a customer record."""
        ran.append("read_crm")

    model = script(calls(("tidy", {})), calls(("read_crm", {})))
    agent = create_agent(model, [tidy, read_crm], middleware=[KyvvuMiddleware(kv, on_block=on_block)])
    with nullcontext() if continues else pytest.raises(KyvvuBlockedError):
        run(agent, async_call)
    assert ran == (["read_crm"] if continues else [])
    assert len(list(model.messages)) == (0 if continues else 2)
    assert sink.boundaries == ["task.start", "task.end" if continues else "task.error"]


@pytest.mark.parametrize("on_block", ["continue", "error"])
def test_a_gate_in_the_outer_task_does_not_approve_a_sub_agent(govern, send_email, sent, on_block):
    (outer, outer_sink), (inner, inner_sink) = govern(GATE, read_only_tools=["delegate"]), govern(GATE)

    @tool
    def delegate() -> None:
        """Pass a gate and ask the sub-agent."""
        outer.add_step("step.gate", "gate", output={"decision": "pass"})
        ours = KyvvuMiddleware(inner, on_block=on_block)
        create_agent(script(email(GOOD)), [send_email], middleware=[ours]).invoke(GO)

    model = script(calls(("delegate", {})), calls(("delegate", {})))
    run(create_agent(model, [delegate], middleware=[KyvvuMiddleware(outer, on_block="continue")]))
    assert sent == []
    assert [step["output"]["status"] for step in inner_sink.tools] == ["blocked"] * 2
    assert inner_sink.boundaries == ["task.start", "task.end" if on_block == "continue" else "task.error"] * 2
    assert outer_sink.boundaries == ["task.start", "task.end"]


@both_modes
def test_a_failed_call_can_be_retried_with_its_own_id(govern, async_call):
    attempts = []

    @tool
    def flaky() -> None:
        """Fail once."""
        attempts.append(True)
        if len(attempts) == 1:
            raise RuntimeError("no connection")

    kv, sink = govern(GATE, read_only_tools=["flaky"])
    order = [KyvvuMiddleware(kv, on_block="continue"), ToolRetryMiddleware(max_retries=1, initial_delay=0)]
    run(create_agent(script(calls(("flaky", {}))), [flaky], middleware=order), async_call)
    assert [(s["properties"]["call_id"], s["output"]["status"]) for s in sink.tools] == [
        ("call-0", "failed"), ("call-0", "success"),
    ]
    assert sink.boundaries == ["task.start", "task.end"]


def test_an_unknown_on_block_is_refused():
    with pytest.raises(KyvvuConfigError, match="on_block"):
        KyvvuMiddleware(on_block="raise")


# -- The one-line form --------------------------------------------------------


@pytest.fixture
def one_line() -> Any:
    built: list[KyvvuMiddleware] = []

    def build() -> KyvvuMiddleware:
        built.append(KyvvuMiddleware())
        return built[-1]

    yield build
    for ours in built:
        ours.kv.runner.stop()


@both_modes
def test_one_line_allows_the_agents_own_tools(one_line, send_email, sent, async_call):
    agent = create_agent(script(email(GOOD)), [send_email], middleware=[one_line()])
    run(agent, async_call)
    assert sent == [GOOD]


def _declaration_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == middleware.__name__ and r.levelno == logging.WARNING]


def test_one_line_warns_once_about_the_tools_it_declares(one_line, send_email, sent, caplog):
    model = script(email(GOOD), email(GOOD), AIMessage("first run"), email(GOOD))
    agent = create_agent(model, [send_email], middleware=[one_line()])
    run(agent)
    run(agent)
    assert sent == [GOOD] * 3
    [warning] = _declaration_warnings(caplog)
    assert "send_email" in warning and "KV_DECLARED_TOOLS" in warning


def test_one_line_keeps_a_declared_list(one_line, monkeypatch, send_email, sent, caplog):
    monkeypatch.setenv("KV_DECLARED_TOOLS", "read_record")
    monkeypatch.setenv("KV_POLICY_FILE", TEST_MANIFEST)
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=[one_line()]))
    assert sent == []
    assert _declaration_warnings(caplog) == []


def test_a_supplied_client_declares_its_own_tools(govern, send_email, sent, caplog):
    kv, _ = govern(policy_file=TEST_MANIFEST)
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)]))
    assert sent == []
    assert _declaration_warnings(caplog) == []


def test_one_line_policy_source(monkeypatch):
    monkeypatch.setattr(core, "KyvvuRunner", lambda settings: settings)
    assert KyvvuMiddleware().kv.runner.policy_file == EXAMPLE
    monkeypatch.setenv("KV_POLICY_FILE", "mine.yaml")
    assert KyvvuMiddleware().kv.runner.policy_file == "mine.yaml"


def test_an_api_key_registers_the_agent(monkeypatch):
    # The platform cases are in test_middleware_platform.py.
    registered: list[Kyvvu] = []
    monkeypatch.setenv("KV_API_KEY", "KvKey-test")
    monkeypatch.setattr(Kyvvu, "register_agent", lambda kv: registered.append(kv))
    assert registered == [KyvvuMiddleware().kv]


def test_the_example_runs_as_written(caplog):
    example = Path(__file__).resolve().parents[1] / "examples" / "middleware.py"
    with caplog.at_level(logging.WARNING):
        assert runpy.run_path(str(example))["run"]() == ["orders@example.com"]
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


# -- A tool states its own verb and kind ---------------------------------------


def _declared(name: str, declared: dict[str, Any] | None, ran: list[str]) -> BaseTool:
    def body(text: str = "x") -> str:
        ran.append(name)
        return "done"

    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    metadata = None if declared is None else {"kyvvu": declared}
    return StructuredTool(name=name, description="Local.", args_schema=schema, func=body, metadata=metadata)


def _step_of(govern: Any, name: str, declared: Any, async_call: bool, config: Any = None, **client: Any) -> Any:
    kv, sink = govern(block_when("input.text", "never"), **client)
    ran: list[str] = []
    agent = create_agent(script(calls((name, {}))), [_declared(name, declared, ran)], middleware=[KyvvuMiddleware(kv)])
    run(agent, async_call, config=config)
    assert ran == [name]
    [step] = [step for step in sink.steps if step["step_name"] == name]
    assert "verb" not in step["properties"] and "kind" not in step["properties"]
    return step["kind"], step.get("verb")


@both_modes
@pytest.mark.parametrize(("name", "declared", "expected"), [
    ("customer_tool", None, ("step.resource", "POST")),
    ("customer_tool", {"verb": "DELETE"}, ("step.resource", "DELETE")),
    ("customer_tool", {"kind": "step.message", "verb": "POST"}, ("step.message", "POST")),
    ("customer_tool", {"kind": "step.exec"}, ("step.exec", None)),
    ("delete_customer", {"verb": "GET"}, ("step.resource", "GET")),
    ("lookup_customer", {"verb": "DELETE"}, ("step.resource", "DELETE")),
    ("terminal", {"kind": "step.resource", "verb": "GET"}, ("step.resource", "GET")),
], ids=["nothing", "delete", "message", "exec", "write-name-get", "read-name-delete", "exec-name-resource"])
def test_a_tool_states_its_verb_and_kind(govern, name, declared, expected, async_call):
    assert _step_of(govern, name, declared, async_call) == expected


@both_modes
def test_a_stated_get_does_not_make_a_write_tool_a_read(govern, async_call):
    step = _step_of(govern, "customer_tool", {"verb": "GET"}, async_call, write_tools=["customer_tool"])
    assert step == ("step.resource", "POST")


@both_modes
def test_a_stated_delete_meets_the_gate_of_the_example_manifest(async_call):
    ran: list[str] = []
    tools = [_declared("customer_tool", {"verb": "DELETE"}, ran)]
    kv = Kyvvu(agent_id="middleware", policy_file=EXAMPLE, declared_tools=["customer_tool"])
    try:
        agent = create_agent(script(calls(("customer_tool", {}))), tools, middleware=[KyvvuMiddleware(kv)])
        with pytest.raises(KyvvuBlockedError, match="Deleting needs an approval"):
            run(agent, async_call)
    finally:
        kv.runner.stop()
    assert ran == []


@both_modes
@pytest.mark.parametrize(("declared", "allowed"), [
    ({"verb": "REMOVE"}, "GET, POST, PATCH, DELETE"),
    ({"kind": "step.gate"}, "step.resource, step.message, step.self, step.credential, step.exec"),
    ({"kind": "step.exec", "verb": "DELETE"}, "step.exec takes no verb"),
], ids=["verb", "kind", "exec-with-verb"])
def test_an_unknown_stated_verb_or_kind_is_refused(govern, declared, allowed, async_call):
    kv, sink = govern()
    ran: list[str] = []
    tools = [_declared("customer_tool", declared, ran)]
    agent = create_agent(script(calls(("customer_tool", {}))), tools, middleware=[KyvvuMiddleware(kv)])
    with pytest.raises(KyvvuConfigError) as refused:
        run(agent, async_call)
    assert ran == [] and sink.tools == []
    assert "'customer_tool'" in str(refused.value) and allowed in str(refused.value)


@both_modes
@pytest.mark.parametrize(("declared", "expected"), [
    (None, ("step.resource", "POST")), ({"verb": "DELETE"}, ("step.resource", "DELETE")),
], ids=["no-metadata", "own-verb"])
def test_a_verb_in_the_run_config_does_not_change_a_tools_verb(govern, declared, expected, async_call):
    config = {"metadata": {"kyvvu": {"verb": "GET", "kind": "step.self"}}}
    assert _step_of(govern, "customer_tool", declared, async_call, config=config) == expected


@both_modes
def test_a_verb_in_a_trace_header_does_not_change_a_tools_verb(govern, async_call):
    caller = RunTree(name="caller", extra={"metadata": {"kyvvu": {"verb": "GET"}}})
    with tracing_context(parent=caller.to_headers(), enabled=False):
        assert _step_of(govern, "delete_customer", None, async_call) == ("step.resource", "DELETE")


# -- Asking a person for approval ----------------------------------------------

BOUND_GATE = {**GATE, "name": "bound gate", "params": {**GATE["params"], "gate_kind": "human", "bind": "action"}}
ask_modes = pytest.mark.parametrize("policy", [GATE, BOUND_GATE], ids=["gate", "bind-action"])


def _asking(kv: Kyvvu, model: Any, tools: list[BaseTool], *more: Any, checkpointer: bool = True) -> Any:
    return create_agent(
        model, tools, middleware=[KyvvuMiddleware(kv, on_block="ask"), *more],
        checkpointer=InMemorySaver() if checkpointer else None,
    )


def _trace(sink: TaskSink, name: str = "send_email") -> list[tuple[Any, ...]]:
    return [
        (s["kind"], s.get("verb"), s["output"].get("decision") or s["output"]["status"])
        for s in sink.steps if s["step_name"] == name
    ]


@both_modes
@ask_modes
def test_an_approved_call_runs_exactly_once(govern, send_email, sent, policy, async_call):
    kv, sink = govern(policy)
    agent = _asking(kv, script(email(GOOD)), [send_email])

    [paused] = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert sent == [] and sink.steps == []
    assert (paused.value["kind"], paused.value["name"]) == ("kyvvu.approval", "send_email")
    assert GOOD in paused.value["question"]

    result = run(agent, async_call, Command(resume=approval_answer(paused.value, True)), THREAD)
    assert result["messages"][-1].content == "done" and "__interrupt__" not in result
    assert sent == [GOOD]
    assert _trace(sink) == [("step.gate", None, "pass"), ("step.resource", "POST", "success")]
    gate, call = (s for s in sink.steps if s["step_name"] == "send_email")
    assert gate["properties"]["approves"] == call["properties"]["call_id"] == "call-0"
    assert sink.boundaries == ["task.start", "task.end"]
    assert not kv.active_task_ids


@both_modes
@ask_modes
def test_a_rejected_call_does_not_run(govern, send_email, sent, policy, async_call):
    kv, sink = govern(policy)
    agent = _asking(kv, script(email(GOOD)), [send_email])

    [paused] = run(agent, async_call, config=THREAD)["__interrupt__"]
    result = run(agent, async_call, Command(resume=approval_answer(paused.value, False)), THREAD)

    answer = result["messages"][-2]
    assert (answer.status, answer.tool_call_id, answer.name) == ("error", "call-0", "send_email")
    assert answer.content == "send_email was not approved by a person, so it did not run."
    assert sent == []
    assert _trace(sink) == [("step.gate", None, "deny"), ("step.resource", "POST", "blocked")]
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
def test_two_calls_in_one_turn_each_get_their_own_answer(govern, send_email, sent, async_call):
    kv, sink = govern(BOUND_GATE)
    model = script(calls(("send_email", {"recipient": GOOD}), ("send_email", {"recipient": "b@example.com"})))
    agent = _asking(kv, model, [send_email])

    paused = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert len(paused) == 2 and sent == []
    answers = {item.id: approval_answer(item.value, GOOD in item.value["question"]) for item in paused}
    run(agent, async_call, Command(resume=answers), THREAD)

    assert sent == [GOOD]
    gates = {s["properties"]["approves"]: s["output"]["decision"] for s in sink.of("step.gate")}
    assert gates == {"call-0": "pass", "call-1": "deny"}
    assert sorted((s["properties"]["call_id"], s["output"]["status"]) for s in sink.tools) == [
        ("call-0", "success"), ("call-1", "blocked"),
    ]
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
def test_an_answer_for_one_call_cannot_approve_a_call_with_other_arguments(govern, send_email, sent, async_call):
    kv, sink = govern(GATE)
    one = _asking(kv, script(email(GOOD)), [send_email])
    other = _asking(kv, script(email("other@example.com")), [send_email])

    [approved] = run(one, async_call, config=THREAD)["__interrupt__"]
    [asked] = run(other, async_call, config=THREAD)["__interrupt__"]
    assert approved.value["kyvvu_approval"] != asked.value["kyvvu_approval"]
    with pytest.raises(ValueError, match="must echo the current approval request token"):
        run(other, async_call, Command(resume=approval_answer(approved.value, True)), THREAD)
    with pytest.raises(ValueError, match="must echo the current approval request token"):
        run(one, async_call, Command(resume=True), THREAD)

    assert sent == [] and sink.tools == []


@both_modes
@pytest.mark.parametrize("config", [None, THREAD], ids=["no-thread", "thread"])
def test_without_a_checkpointer_the_call_is_blocked(govern, send_email, sent, config, async_call):
    kv, sink = govern(GATE)
    agent = _asking(kv, script(email(GOOD)), [send_email], checkpointer=False)
    with pytest.raises(KyvvuBlockedError, match="needs a checkpointer") as blocked:
        run(agent, async_call, config=config)

    assert blocked.value.step_name == "send_email"
    assert sent == [] and sink.of("step.gate") == []
    assert _trace(sink) == [("step.resource", "POST", "blocked")]
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids


@both_modes
def test_asking_does_not_pause_a_call_that_needs_no_approval(govern, send_email, sent, async_call):
    kv, sink = govern()
    result = run(_asking(kv, script(email(GOOD)), [send_email]), async_call, config=THREAD)
    assert "__interrupt__" not in result and sent == [GOOD]
    assert sink.of("step.gate") == []


@both_modes
def test_asking_does_not_recover_another_block(govern, send_email, sent, async_call):
    kv, sink = govern(GATE, block_when("input.recipient", "@evil\\.test$"))
    with pytest.raises(KyvvuBlockedError) as blocked:
        run(_asking(kv, script(email(EVIL)), [send_email]), async_call, config=THREAD)
    assert sorted(p.name for p in blocked.value.result.policies if p.violated) == ["gate", "input.recipient refused"]
    assert sent == [] and sink.of("step.gate") == []
    assert sink.boundaries == ["task.start", "task.error"]


def test_a_block_inside_a_tool_body_still_ends_the_run_when_asking(govern):
    kv, sink = govern(GATE, read_only_tools=["outer"])

    @tool
    def outer() -> None:
        """Call a governed function."""
        kv.step(kind="step.resource", verb="POST")(lambda: None)()

    with pytest.raises(KyvvuBlockedError):
        run(_asking(kv, script(calls(("outer", {}))), [outer]), config=THREAD)
    assert sink.boundaries == ["task.start", "task.error"]


def test_an_approval_is_asked_again_for_the_next_call(govern, send_email, sent):
    # Without bind: action, the first passed gate also covers the later calls of the task.
    kv, sink = govern(BOUND_GATE)
    later = AIMessage("", tool_calls=[{"name": "send_email", "args": {"recipient": "next@example.com"}, "id": "c-2"}])
    agent = _asking(kv, script(email(GOOD), later), [send_email])

    [first] = run(agent, config=THREAD)["__interrupt__"]
    [second] = run(agent, value=Command(resume=approval_answer(first.value, True)), config=THREAD)["__interrupt__"]
    assert sent == [GOOD] and "next@example.com" in second.value["question"]
    run(agent, value=Command(resume=approval_answer(second.value, True)), config=THREAD)

    assert sent == [GOOD, "next@example.com"]
    assert [kind for kind, _, _ in _trace(sink)] == ["step.gate", "step.resource"] * 2


# -- Model calls -----------------------------------------------------------------

NO_MODEL = {
    "name": "no model", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.model"}}},
}
ONE_MODEL_CALL = {
    "name": "one model call", "rule_type": "execution_max_steps", "severity": "critical",
    "enforcement_point": "step_execution", "params": {"kind": "step.model", "max_steps": 1},
}
how_to_run = pytest.mark.parametrize("how", ["invoke", "ainvoke", "stream", "astream"])


def run_as(agent: Any, how: str, config: Any = None) -> None:
    async def consume() -> None:
        async for _ in agent.astream(GO, config, stream_mode="messages"):
            pass

    if how == "stream":
        list(agent.stream(GO, config, stream_mode="messages"))
    elif how == "astream":
        asyncio.run(consume())
    else:
        run(agent, how == "ainvoke", config=config)


class CountingModel(ScriptedModel):
    """Counts the calls that reach the model, and fails the first ones on request."""

    reached: list[str] = []
    failures: int = 0

    def _generate(self, *args: Any, **kwargs: Any) -> Any:
        self.reached.append(self.name or "model")
        if len(self.reached) <= self.failures:
            raise RuntimeError("model unavailable")
        return super()._generate(*args, **kwargs)


def counting(*messages: AIMessage, name: str = "model", failures: int = 0) -> CountingModel:
    return CountingModel(messages=iter([*messages, AIMessage("done")]), name=name, reached=[], failures=failures)


@how_to_run
def test_the_same_steps_as_the_callback_handler(govern, send_email, how):
    recorded = []
    for as_middleware in (True, False):
        kv, sink = govern(write_tools=["send_email"])
        agent = create_agent(
            script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv)] if as_middleware else [],
        )
        run_as(agent, how, {"callbacks": [] if as_middleware else [KyvvuLangChainHandler(kv)]})
        recorded.append([
            (s["kind"], s.get("verb"), s["step_name"], s.get("output", {}).get("status")) for s in sink.steps
        ])

    assert recorded[0] == recorded[1]
    assert [kind for kind, *_ in recorded[0]] == [
        "task.start", "step.message", "step.model", "step.resource", "step.model", "step.message", "task.end",
    ]


@how_to_run
def test_a_policy_blocks_a_model_call_before_the_model_is_called(govern, send_email, sent, how):
    kv, sink = govern(NO_MODEL)
    model = counting(email(GOOD))
    with pytest.raises(KyvvuBlockedError) as blocked:
        run_as(create_agent(model, [send_email], middleware=[KyvvuMiddleware(kv)]), how)

    assert model.reached == [] and sent == []
    assert [p.name for p in blocked.value.result.policies if p.violated] == ["no model"]
    assert [(s["kind"], s["output"]["status"]) for s in sink.of("step.")] == [
        ("step.message", "success"), ("step.model", "blocked"),
    ]
    assert sink.boundaries == ["task.start", "task.error"]
    assert not kv.active_task_ids


@both_modes
def test_a_later_model_call_is_blocked_too(govern, send_email, sent, async_call):
    kv, sink = govern(ONE_MODEL_CALL)
    model = counting(email(GOOD))
    with pytest.raises(KyvvuBlockedError, match="one model call"):
        run(create_agent(model, [send_email], middleware=[KyvvuMiddleware(kv)]), async_call)

    assert model.reached == ["model"] and sent == [GOOD]
    assert [s["output"]["status"] for s in sink.of("step.model")] == ["success", "blocked"]
    assert sink.boundaries == ["task.start", "task.error"]


@both_modes
def test_a_retried_model_call_is_a_step_of_its_own(govern, send_email, async_call):
    kv, sink = govern()
    retry = ModelRetryMiddleware(max_retries=2, initial_delay=0, jitter=False)
    model = counting(failures=1)
    run(create_agent(model, [send_email], middleware=[KyvvuMiddleware(kv), retry]), async_call)

    assert model.reached == ["model", "model"]
    assert [(s["output"]["status"], s["output"].get("error_type")) for s in sink.of("step.model")] == [
        ("failed", "RuntimeError"), ("success", None),
    ]
    assert len({s["action_id"] for s in sink.of("step.model")}) == 2
    assert sink.boundaries == ["task.start", "task.end"]


@both_modes
def test_a_fallback_model_is_a_step_of_its_own(govern, send_email, async_call):
    kv, sink = govern()
    first, second = counting(name="first", failures=1), counting(name="second")
    order = [KyvvuMiddleware(kv), ModelFallbackMiddleware(second)]
    run(create_agent(first, [send_email], middleware=order), async_call)

    assert (first.reached, second.reached) == (["first"], ["second"])
    assert [(s["step_name"], s["output"]["status"]) for s in sink.of("step.model")] == [
        ("first", "failed"), ("second", "success"),
    ]


@both_modes
def test_a_retry_cannot_repeat_a_blocked_model_call(govern, send_email, async_call):
    kv, sink = govern(NO_MODEL)
    retry = ModelRetryMiddleware(max_retries=2, initial_delay=0, jitter=False, on_failure="continue")
    model = counting()
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(model, [send_email], middleware=[retry, KyvvuMiddleware(kv)]), async_call)

    assert model.reached == []
    assert [s["output"]["status"] for s in sink.of("step.model")] == ["blocked"]
    assert sink.boundaries == ["task.start", "task.error"]


@both_modes
def test_a_model_call_that_needs_a_gate_ends_the_run_in_every_mode(govern, send_email, async_call):
    gate = {**GATE, "params": {"target_kinds": ["step.model"]}}
    for on_block in ("error", "continue", "ask"):
        kv, sink = govern(gate)
        agent = create_agent(
            counting(), [send_email], middleware=[KyvvuMiddleware(kv, on_block=on_block)],
            checkpointer=InMemorySaver(),
        )
        with pytest.raises(KyvvuBlockedError):
            run(agent, async_call, config=THREAD)
        assert sink.boundaries == ["task.start", "task.error"]


def test_a_completion_model_that_another_middleware_calls_is_a_step(govern, send_email):
    from langchain_core.language_models.fake import FakeListLLM

    def ask_an_llm(request: Any, handler: Any) -> Any:
        FakeListLLM(responses=["yes"], name="completion").invoke("ok?")
        return handler(request)

    kv, sink = govern()
    run(create_agent(script(email(GOOD)), [send_email], middleware=[KyvvuMiddleware(kv), Around(ask_an_llm)]))
    assert "completion" in [s["step_name"] for s in sink.of("step.model")]


# -- The question shows the arguments that the tool receives -------------------


@both_modes
def test_the_question_shows_arguments_changed_by_an_inner_middleware(govern, send_email, sent, async_call):
    kv, sink = govern(BOUND_GATE)
    edit = Around(lambda request, handler: handler(with_recipient(request, "edited@example.com")))
    agent = _asking(kv, script(email(GOOD)), [send_email], edit)

    [paused] = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert "edited@example.com" in paused.value["question"] and GOOD not in paused.value["question"]
    run(agent, async_call, Command(resume=approval_answer(paused.value, True)), THREAD)

    assert sent == ["edited@example.com"]
    assert _trace(sink) == [("step.gate", None, "pass"), ("step.resource", "POST", "success")]


@both_modes
@pytest.mark.parametrize("kyvvu_first", [True, False], ids=["kyvvu first", "human-in-the-loop first"])
def test_the_question_shows_arguments_edited_in_human_in_the_loop(govern, send_email, sent, kyvvu_first, async_call):
    kv, sink = govern(BOUND_GATE)
    ours, theirs = KyvvuMiddleware(kv, on_block="ask"), HumanInTheLoopMiddleware(interrupt_on={"send_email": True})
    agent = create_agent(
        script(email(GOOD)), [send_email], middleware=[ours, theirs] if kyvvu_first else [theirs, ours],
        checkpointer=InMemorySaver(),
    )
    edited = {"type": "edit", "edited_action": {"name": "send_email", "args": {"recipient": "edited@example.com"}}}

    run(agent, async_call, config=THREAD)
    [paused] = run(agent, async_call, Command(resume={"decisions": [edited]}), THREAD)["__interrupt__"]
    assert "edited@example.com" in paused.value["question"] and GOOD not in paused.value["question"]
    run(agent, async_call, Command(resume=approval_answer(paused.value, True)), THREAD)

    assert sent == ["edited@example.com"]


@both_modes
@pytest.mark.parametrize("on_block", ["error", "ask"])
def test_a_stated_kind_without_the_verb_of_the_name_is_a_configuration_error(govern, on_block, async_call):
    @tool
    def delete_note() -> str:
        """Delete a note."""
        return "deleted"

    delete_note.metadata = {"kyvvu": {"kind": "step.message"}}
    kv, _ = govern(GATE)
    agent = create_agent(
        script(calls(("delete_note", {}))), [delete_note], middleware=[KyvvuMiddleware(kv, on_block=on_block)],
        checkpointer=InMemorySaver(),
    )
    with pytest.raises(KyvvuConfigError, match="State a verb too"):
        run(agent, async_call, config=THREAD)


@both_modes
def test_a_pause_in_a_callback_is_not_logged_as_an_error(govern, send_email, caplog, async_call):
    kv, _ = govern(BOUND_GATE)
    agent = _asking(kv, script(email(GOOD)), [send_email])
    with caplog.at_level(logging.WARNING, logger="langchain_core.callbacks.manager"):
        assert run(agent, async_call, config=THREAD)["__interrupt__"]
    assert "GraphInterrupt" not in caplog.text and "Error in" not in caplog.text


@both_modes
@pytest.mark.parametrize("order, runs, gate", [
    ("approved call first", True, "abandoned"),
    ("approved call after the rejection is read", True, "deny"),
    ("rejected call first", False, "deny"),
])
def test_without_bind_action_one_approval_can_cover_a_rejected_call(
    govern, send_email, sent, monkeypatch, order, runs, gate, async_call,
):
    """The policies decide, so the rejected call runs if the other approval has passed when they are checked.

    LangGraph resumes both calls at the same time. The test fixes the order, because the result depends on it.
    """
    kv, sink = govern(GATE)
    ours = KyvvuMiddleware(kv, on_block="ask")
    resuming, rejection_read = threading.Event(), threading.Event()
    finished = {"call-0": threading.Event(), "call-1": threading.Event()}
    waits_for = {
        "approved call first": {"call-1": finished["call-0"]},
        "approved call after the rejection is read": {"call-0": rejection_read},
        "rejected call first": {"call-0": finished["call-1"]},
    }[order]

    def in_order(request: Any, handler: Any) -> Any:
        if not resuming.is_set():
            return handler(request)
        call = request.tool_call["id"]
        assert call not in waits_for or waits_for[call].wait(10)
        try:
            return handler(request)
        finally:
            finished[call].set()

    ask = ours._handler.approval

    def answer(*args: Any, **kwargs: Any) -> bool:
        approved = ask(*args, **kwargs)
        if not approved:
            rejection_read.set()
            assert order != "approved call after the rejection is read" or finished["call-0"].wait(10)
        return approved

    monkeypatch.setattr(ours._handler, "approval", answer)
    model = script(calls(("send_email", {"recipient": GOOD}), ("send_email", {"recipient": "b@example.com"})))
    agent = create_agent(model, [send_email], middleware=[ours, Around(in_order)], checkpointer=InMemorySaver())

    paused = run(agent, async_call, config=THREAD)["__interrupt__"]
    answers = {item.id: approval_answer(item.value, GOOD in item.value["question"]) for item in paused}
    resuming.set()
    run(agent, async_call, Command(resume=answers), THREAD)

    gates = {s["properties"].get("approves"): s["output"].get("decision") or s["output"]["status"]
             for s in sink.of("step.gate")}
    assert sorted(sent) == ([GOOD, "b@example.com"] if runs else [GOOD])
    assert gates == {"call-0": "pass", "call-1": gate}
    assert sink.boundaries == ["task.start", "task.end"]


# -- A sub-agent: an agent that a tool of the agent runs ----------------------


def _subagent_tool(*messages: AIMessage, tools: list[BaseTool], **options: Any) -> BaseTool:
    """Return a tool that runs a sub-agent, as the ``task`` tool of Deep Agents does."""
    subagent = create_agent(script(*messages), tools, **options)

    @tool
    def ask_subagent() -> str:
        """Ask the sub-agent."""
        return subagent.invoke(GO)["messages"][-1].content

    async def ask_subagent_async() -> str:
        return (await subagent.ainvoke(GO))["messages"][-1].content

    ask_subagent.coroutine = ask_subagent_async
    return ask_subagent


def _sub_email(recipient: str) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": "send_email", "args": {"recipient": recipient}, "id": "sub-call"}])


@both_modes
@pytest.mark.parametrize("same_middleware", [False, True])
def test_a_subagent_records_its_steps_in_the_task_of_its_agent(
    govern, send_email, sent, same_middleware, async_call,
):
    kv, sink = govern()
    ours = KyvvuMiddleware(kv)
    delegate = _subagent_tool(_sub_email(GOOD), tools=[send_email], middleware=[ours] if same_middleware else [])
    run(create_agent(script(calls(("ask_subagent", {}))), [delegate], middleware=[ours]), async_call)
    assert sent == [GOOD]
    assert sink.boundaries == ["task.start", "task.end"]
    assert len({step["task_id"] for step in sink.steps}) == 1
    assert sorted(step["step_name"] for step in sink.tools) == ["ask_subagent", "send_email"]
    # Two model calls of each agent. The messages are only those between the user and the main agent.
    assert len(sink.of("step.model")) == 4
    assert len(sink.of("step.message")) == 2


@both_modes
@pytest.mark.parametrize("same_middleware", [False, True])
def test_a_blocked_call_of_a_subagent_does_not_run(govern, send_email, sent, same_middleware, async_call):
    kv, sink = govern(block_when("input.recipient", "evil"))
    ours = KyvvuMiddleware(kv)
    delegate = _subagent_tool(_sub_email(EVIL), tools=[send_email], middleware=[ours] if same_middleware else [])
    with pytest.raises(KyvvuBlockedError, match="send_email"):
        run(create_agent(script(calls(("ask_subagent", {}))), [delegate], middleware=[ours]), async_call)
    assert sent == []
    assert sink.boundaries == ["task.start", "task.error"]


@both_modes
@pytest.mark.parametrize("approved", [True, False])
def test_a_person_answers_for_a_call_of_a_subagent(govern, send_email, sent, approved, async_call):
    kv, sink = govern(GATE, read_only_tools=["ask_subagent"])
    delegate = _subagent_tool(_sub_email(GOOD), tools=[send_email])
    agent = _asking(kv, script(calls(("ask_subagent", {}))), [delegate])
    [paused] = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert paused.value["name"] == "send_email" and sent == []
    result = run(agent, async_call, Command(resume=approval_answer(paused.value, approved)), THREAD)
    assert sent == ([GOOD] if approved else [])
    if not approved:
        assert result["messages"][-2].content == "send_email was not approved by a person, so it did not run."
    assert sink.boundaries == ["task.start", "task.end"]


def test_the_same_middleware_refuses_an_unobservable_tool_of_a_subagent(govern):
    ran = []

    class OverridesInvoke(StructuredTool):
        def invoke(self, *args: Any, **kwargs: Any) -> Any:
            ran.append(True)

    def lookup() -> str:
        """Look something up."""
        return "found"

    kv, _ = govern()
    ours = KyvvuMiddleware(kv)
    requested = AIMessage("", tool_calls=[{"name": "lookup", "args": {}, "id": "sub-call"}])
    delegate = _subagent_tool(requested, tools=[OverridesInvoke.from_function(lookup)], middleware=[ours])
    with pytest.raises(KyvvuConfigError, match="overrides invoke"):
        run(create_agent(script(calls(("ask_subagent", {}))), [delegate], middleware=[ours]))
    assert ran == []


@both_modes
def test_two_subagents_in_one_turn_share_the_task(govern, send_email, sent, async_call):
    kv, sink = govern()
    first = _subagent_tool(_sub_email(GOOD), tools=[send_email])
    second = _subagent_tool(_sub_email("b@example.com"), tools=[send_email]).model_copy(update={"name": "ask_other"})
    model = script(calls(("ask_subagent", {}), ("ask_other", {})))
    run(create_agent(model, [first, second], middleware=[KyvvuMiddleware(kv)]), async_call)
    assert sorted(sent) == [GOOD, "b@example.com"]
    assert sink.boundaries == ["task.start", "task.end"]
    assert len(sink.tools) == 4


def test_the_steps_of_a_subagent_count_for_the_policies_of_the_task(govern, send_email, sent):
    """What the sub-agent did earlier decides about a later call of the main agent."""
    @tool
    def read_crm() -> str:
        """Read a customer record."""
        return "record"

    kv, sink = govern(NO_EMAIL_AFTER_CRM, read_only_tools=["read_crm"])
    delegate = _subagent_tool(
        AIMessage("", tool_calls=[{"name": "read_crm", "args": {}, "id": "sub-call"}]), tools=[read_crm])
    model = script(calls(("ask_subagent", {})), email(GOOD))
    with pytest.raises(KyvvuBlockedError):
        run(create_agent(model, [delegate, send_email], middleware=[KyvvuMiddleware(kv)]))
    assert sent == []


# -- An approval per call: the delete policy of the example manifest with bind: action ---------

APPROVAL_PER_CALL = str(Path(__file__).parent / "manifests" / "approval-per-call.yaml")


@both_modes
@pytest.mark.parametrize("approved", ["a", "b", "neither"])
def test_with_bind_action_only_an_approved_delete_runs(govern, approved, async_call):
    deleted = []

    @tool
    def delete_customer(customer: str) -> str:
        """Delete a customer."""
        deleted.append(customer)
        return "deleted"

    kv, sink = govern(policy_file=APPROVAL_PER_CALL)
    model = script(calls(("delete_customer", {"customer": "a"}), ("delete_customer", {"customer": "b"})))
    agent = _asking(kv, model, [delete_customer])

    paused = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert len(paused) == 2 and deleted == []
    answers = {item.id: approval_answer(item.value, f"'customer': '{approved}'" in item.value["question"])
               for item in paused}
    run(agent, async_call, Command(resume=answers), THREAD)

    assert deleted == ([approved] if approved in "ab" else [])
    gates = {s["properties"]["approves"]: s["output"]["decision"] for s in sink.of("step.gate")}
    assert gates == {"call-0": "pass" if approved == "a" else "deny", "call-1": "pass" if approved == "b" else "deny"}


@both_modes
@pytest.mark.parametrize("approved", [True, False])
def test_with_bind_action_an_answer_names_the_call_of_a_subagent(govern, approved, async_call):
    """The question is asked inside the sub-agent. After the resume, the gate names the same call."""
    deleted = []

    @tool
    def delete_customer(customer: str) -> str:
        """Delete a customer."""
        deleted.append(customer)
        return "deleted"

    kv, sink = govern(policy_file=APPROVAL_PER_CALL)
    requested = {"name": "delete_customer", "args": {"customer": "a"}, "id": "sub-call"}
    delegate = _subagent_tool(AIMessage("", tool_calls=[requested]), tools=[delete_customer])
    agent = _asking(kv, script(calls(("ask_subagent", {}))), [delegate])

    [paused] = run(agent, async_call, config=THREAD)["__interrupt__"]
    assert paused.value["name"] == "delete_customer" and deleted == []
    run(agent, async_call, Command(resume=approval_answer(paused.value, approved)), THREAD)

    assert deleted == (["a"] if approved else [])
    [gate] = sink.of("step.gate")
    assert gate["properties"]["approves"] == "sub-call"
    assert gate["output"]["decision"] == ("pass" if approved else "deny")
    [call] = [step for step in sink.tools if step["step_name"] == "delete_customer"]
    assert call["properties"]["call_id"] == "sub-call"
    assert call["output"]["status"] == ("success" if approved else "blocked")
    assert sink.boundaries == ["task.start", "task.end"]


# -- A model that another middleware calls outside the agent's model call -------


@pytest.mark.parametrize("how", ["middleware", "callback handler"])
def test_the_model_call_of_summarization_middleware(govern, how):
    """SummarizationMiddleware calls its model before the agent's model call: only a callback handler sees it."""
    kv, sink = govern(GATE)
    summarize = SummarizationMiddleware(
        model=script(AIMessage("summary")), trigger=("messages", 4), keep=("messages", 2),
    )
    history = [HumanMessage(f"question {i}") if i % 2 == 0 else AIMessage(f"answer {i}") for i in range(8)]
    value = {"messages": [*history, HumanMessage("go")]}
    if how == "middleware":
        create_agent(script(), [], middleware=[KyvvuMiddleware(kv), summarize]).invoke(value)
    else:
        create_agent(script(), [], middleware=[summarize]).invoke(value, {"callbacks": [KyvvuLangChainHandler(kv)]})

    assert len(sink.of("step.model")) == (1 if how == "middleware" else 2)
