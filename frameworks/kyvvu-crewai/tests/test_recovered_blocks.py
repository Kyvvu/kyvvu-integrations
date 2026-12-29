"""A crew continues after a tool call that only needs an approval, and stops after every other block."""
import asyncio
import json
from threading import Event

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted, register_after_tool_call_hook, register_before_tool_call_hook
from crewai.lite_agent import LiteAgent
from crewai.tools import tool
from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _active_tools
from kyvvu_integration_tests.recovery import GATE_SITUATIONS, XYZ_GATE, check_gate_example

from test_real_crewai_trace import BatchSink, ScriptedLLM

USER_INPUT = ("step.message", "GET", "user_input", "allow", {"status": "received"})
PASS_GATE = ("step.resource", "GET", "pass_gate", "allow", {"status": "success"})
ANSWER = ("step.message", "POST", "crew_output", "allow", {"status": "success"})
NEEDS_APPROVAL = "send_email was blocked because it needs an approval first. After the approval, make a new tool call."


class Model(ScriptedLLM):
    """Makes the calls of one reply at a time, as text or as function calls."""

    native: bool
    prompts: list[str] = []

    def supports_function_calling(self):
        return self.native

    def call(self, messages, **kwargs):
        self.prompts.append(str(messages))
        reply = json.loads(super().call(messages, **kwargs))
        if isinstance(reply, str):
            return reply if self.native else f"Final Answer: {reply}"
        if self.native:
            return [{"id": f"{self.calls}-{index}", "type": "function", "function": {
                "name": name, "arguments": json.dumps(arguments),
            }} for index, (name, arguments) in enumerate(reply)]
        [(name, arguments)] = reply
        return f"Thought: act\nAction: {name}\nAction Input: {json.dumps(arguments)}"


def make_crew(tools, *replies, native=False):
    model = Model(model="scripted", native=native, prompts=[], responses=[json.dumps(reply) for reply in replies])
    agent = Agent(role="Operator", goal="Send", backstory="Offline test", llm=model, tools=tools, max_iter=8)
    return Crew(agents=[agent], tasks=[Task(description="Send", expected_output="done", agent=agent)])


def needs_gate(kind="step.resource", verb="POST", **params):
    return {
        "name": "approval", "rule_type": "step_requires_gate", "severity": "critical",
        "enforcement_point": "step_execution", "params": {"target_kinds": [kind], "target_verb": verb, **params},
    }


FORBIDDEN = {
    "name": "forbidden", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {
        "rule_type": "field_matches_regex", "params": {"field": "input.tool_args.to", "pattern": "mallory"},
    }},
}


class World:
    def __init__(self, listener_factory, policies):
        self.kv = Kyvvu(agent_id="recovery", api_key="", log_location="none", policies=policies,
                        read_only_tools=["delegate", "slow_read"], write_tools=["send_email"])
        self.sink = BatchSink()
        self.kv.runner._exporters.append(self.sink)
        self.listener = listener_factory(self.kv)
        self.sent = sent = []

        @tool("send_email")
        def send_email(to: str = "alice") -> str:
            """Send an email."""
            sent.append(to)
            return "sent"

        self.send_email = send_email

    def steps(self):
        assert crewai_event_bus.flush(timeout=10)
        self.kv.runner.flush()
        [batch] = self.sink.batches
        return batch["steps"]

    def outcomes(self):
        return [(step["step_name"], step["output"]["status"]) for step in self.steps()
                if step["kind"] == "step.resource"]


@pytest.fixture
def world(listener_factory):
    worlds = []

    def make(*policies):
        worlds.append(World(listener_factory, list(policies)))
        return worlds[-1]

    yield make
    for made in worlds:
        made.kv.runner.stop()
        listener = made.listener
        assert not any((
            listener.pending_steps, listener.start_times, listener._runs, listener._event_runs, listener._task_runs,
            listener._tool_hook_runs.get(), listener._llm_hook_runs.get(), listener.owned_tasks,
            made.kv.active_task_ids, _active_tools.get(),
        ))


@pytest.mark.parametrize("native", [False, True], ids=["text", "function calling"])
@pytest.mark.parametrize("situation", GATE_SITUATIONS)
def test_an_agent_continues_after_a_gate_block(listener_factory, situation, native):
    seen = []

    def run(kv, plan):
        listener = listener_factory(kv)
        tools = {step.__name__: tool(step.__name__)(step) for step in plan}
        crew = make_crew(list(tools.values()), *([(step.__name__, {})] for step in plan), "done", native=native)
        seen.extend((listener, crew.agents[0].llm))
        try:
            assert str(listener.kickoff(crew)) == "done"
        except HookAborted as exc:
            raise exc.__cause__ from None

    check_gate_example(run, situation, before=[USER_INPUT], gate=[XYZ_GATE, PASS_GATE], after=[ANSWER])
    listener, model = seen
    hard = situation == "other policy"
    assert listener.is_blocked == hard
    assert (NEEDS_APPROVAL in model.prompts[-1]) != hard


@pytest.mark.parametrize("kickoff", [
    lambda crew: crew.kickoff(), lambda crew: asyncio.run(crew.kickoff_async()),
    lambda crew: asyncio.run(crew.akickoff()),
], ids=["kickoff", "kickoff_async", "akickoff"])
def test_a_direct_kickoff_continues_after_a_gate_block(world, kickoff):
    w = world(needs_gate())
    crew = make_crew([w.send_email], [("send_email", {})], "done")
    assert str(kickoff(crew)) == "done"
    assert w.outcomes() == [("send_email", "blocked")]
    assert w.steps()[-1]["kind"] == "task.end"
    assert not w.listener.is_blocked


@pytest.mark.parametrize("replies", [
    [[("send_email", {})], [("send_email", {"to": "mallory"})]],
    [[("send_email", {}), ("send_email", {"to": "mallory"})]],
    [[("send_email", {"to": "mallory"}), ("send_email", {})]],
], ids=["later", "beside", "before"])
def test_another_block_still_ends_the_run(world, replies):
    w = world(needs_gate(), FORBIDDEN)
    crew = make_crew([w.send_email], *replies, "done", native=True)
    with pytest.raises(HookAborted, match="forbidden") as raised:
        w.listener.kickoff(crew)
    assert w.listener.blocked_exception is raised.value.__cause__
    assert crew.agents[0].llm.calls == len(replies)
    assert w.sent == []
    assert w.steps()[-1]["kind"] == "task.error"


@pytest.mark.parametrize(("native", "window"), [(False, 1), (True, 2)], ids=["text", "function calling"])
def test_a_gate_block_on_the_final_arguments_does_not_end_the_run(world, native, window):
    """The second gate makes the first one too old. With function calling, the model step is still open here."""
    w = None
    register_before_tool_call_hook(lambda call: w.listener.gate("first", decision="pass"))
    w = world(needs_gate(max_steps_since_gate=window))
    register_before_tool_call_hook(lambda call: w.listener.gate("second", decision="deny"))
    crew = make_crew([w.send_email], [("send_email", {})], "done", native=native)
    assert str(w.listener.kickoff(crew)) == "done"
    assert w.sent == []
    assert [step["step_name"] for step in w.steps() if step["kind"] in ("step.gate", "step.resource")] == [
        "first", "second", "send_email",
    ]
    assert NEEDS_APPROVAL in crew.agents[0].llm.prompts[1]
    assert w.steps()[-1]["kind"] == "task.end"


@pytest.mark.parametrize("agent_type", [Agent, LiteAgent])
def test_a_call_refused_inside_a_tool_does_not_settle_that_tool(world, agent_type):
    w = world(needs_gate())
    active = []

    @tool("delegate")
    def delegate() -> str:
        """Let another agent try to send."""
        model = make_crew([w.send_email], [("send_email", {})], "inner done").agents[0].llm
        inner = agent_type(role="Inner", goal="Send", backstory="Offline test", llm=model, tools=[w.send_email])
        answer = str(inner.kickoff("Send"))
        active.append(([name for name, _ in _active_tools.get()], w.kv.current_task_id in w.kv.active_task_ids))
        return answer

    assert str(w.listener.kickoff(make_crew([delegate], [("delegate", {})], "done"))) == "done"
    assert active == [(["delegate"], True)]
    assert w.outcomes() == [("send_email", "blocked"), ("delegate", "success")]


def test_a_refused_call_leaves_a_parallel_call_running(world):
    reading, refused = Event(), Event()
    register_before_tool_call_hook(lambda call: None if call.tool_name == "slow_read" else reading.wait(10) and None)
    w = world(needs_gate())
    register_after_tool_call_hook(lambda call: refused.set() if call.tool_name == "send_email" else None)

    @tool("slow_read")
    def slow_read() -> str:
        """Read until the other call is refused."""
        reading.set()
        assert refused.wait(10)
        return "read"

    crew = make_crew([slow_read, w.send_email], [("slow_read", {}), ("send_email", {})], "done", native=True)
    assert str(w.listener.kickoff(crew)) == "done"
    assert w.outcomes() == [("send_email", "blocked"), ("slow_read", "success")]


def test_an_approval_from_code_is_not_something_the_agent_can_ask_for(world):
    w = world(needs_gate(gate_kind="guardrail"))
    with pytest.raises(HookAborted):
        w.listener.kickoff(make_crew([w.send_email], [("send_email", {})], "done"))
    assert w.steps()[-1]["kind"] == "task.error"


@pytest.mark.parametrize(("policy", "model_calls"), [
    (needs_gate("step.message", "GET"), 0), (needs_gate("step.model", None), 0),
    (needs_gate("step.message", "POST"), 1),
], ids=["input", "model", "answer"])
def test_only_a_tool_call_can_wait_for_an_approval(world, policy, model_calls):
    w = world(policy)
    crew = make_crew([], "done")
    with pytest.raises(HookAborted, match="approval") as raised:
        w.listener.kickoff(crew)
    assert isinstance(raised.value.__cause__, KyvvuBlockedError)
    assert w.listener.blocked_exception is raised.value.__cause__
    assert crew.agents[0].llm.calls == model_calls
    assert w.steps()[-1]["kind"] == "task.error"


@pytest.mark.parametrize("native_approval", [False, True], ids=["gate", "approval"])
def test_a_gate_that_needs_an_approval_ends_the_run(world, monkeypatch, native_approval):
    w = None
    if native_approval:
        register_before_tool_call_hook(lambda call: w.listener.approval(call, "Send?", name="review"))
    w = world(needs_gate("step.gate", None))
    monkeypatch.setattr("builtins.input", lambda: pytest.fail("the question was asked"))
    reported = []
    on_block = w.listener.on_block
    monkeypatch.setattr(w.listener, "on_block", lambda task, exc: (reported.append(exc.step_name), on_block(task, exc)))

    @tool("ask")
    def ask() -> None:
        """Record a decision."""
        w.listener.gate("review", decision="pass")

    with pytest.raises(HookAborted, match="approval") as raised:
        w.listener.kickoff(make_crew([ask], [("ask", {})], "done"))
    assert reported == ["review"]
    assert w.listener.blocked_exception is raised.value.__cause__
    assert w.steps()[-1]["kind"] == "task.error"


def test_a_gate_from_on_block_that_needs_an_approval_is_kept(world, monkeypatch):
    w = world(needs_gate(target_kinds=["step.resource", "step.gate"], target_verb=None))
    on_block = w.listener.on_block

    def escalate(task, exc):
        on_block(task, exc)
        if exc.step_name == "send_email":
            w.listener.gate("escalated", decision="deny")

    monkeypatch.setattr(w.listener, "on_block", escalate)
    with pytest.raises(HookAborted, match="escalated"):
        w.listener.kickoff(make_crew([w.send_email], [("send_email", {})], "done"))
    assert w.listener.is_blocked


def test_a_block_for_another_reason_keeps_the_text_of_crewai(world):
    w = world(FORBIDDEN)
    w.send_email.result_as_answer = True
    crew = make_crew([w.send_email], [("send_email", {"to": "mallory"})], native=True)
    assert str(crew.kickoff()) == "Tool execution blocked by hook. Tool: send_email"
    assert w.listener.is_blocked
    assert w.steps()[-1]["kind"] == "task.error"


def test_a_direct_kickoff_reports_an_answer_that_needs_an_approval(world):
    w = world(needs_gate("step.message", "POST"))
    make_crew([], "done").kickoff()
    assert w.steps()[-1]["kind"] == "task.error"
    assert w.listener.is_blocked
