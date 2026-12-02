"""Real CrewAI dispatch and kickoff regressions for approval scope and recovery."""
import pytest
from crewai.events import CrewKickoffStartedEvent, CrewKickoffCompletedEvent
from crewai.events.event_bus import crewai_event_bus
from crewai.crews.crew_output import CrewOutput
from crewai.hooks import HookAborted, ToolCallHookContext, register_before_tool_call_hook
from crewai.hooks.tool_hooks import run_before_tool_call_hooks, run_after_tool_call_hooks
from kyvvu import Kyvvu

from test_real_crewai_trace import BatchSink, ScriptedLLM, _crew
from test_real_crewai_block_quiet import _tool_crew


def test_approval_is_adjacent_and_identifies_only_its_tool_call(listener_factory, monkeypatch):
    kv = Kyvvu(agent_id="scope", api_key="", log_location="none", policies=[{
        "name": "approve", "rule_type": "step_requires_gate", "severity": "critical",
        "enforcement_point": "step_execution", "params": {
            "target_kinds": ["step.resource"], "gate_kind": "human", "max_steps_since_gate": 1,
        },
    }])
    sink = BatchSink()
    kv.runner._exporters.append(sink)
    crew, bodies = _tool_crew()
    prompts = []

    def approve(call):
        if call.tool_input["record"] == "first":
            prompts.append(call.tool_input["record"])
            listener.approval(call, "Approve first only?")

    register_before_tool_call_hook(approve)
    listener = listener_factory(kv)
    monkeypatch.setattr("builtins.input", lambda: "approve")
    structured = crew.agents[0].tools[0].to_structured_tool()
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name="scope", inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        for value in ("first", "second"):
            call = ToolCallHookContext(tool_name="delete_record", tool_input={"record": value}, tool=structured,
                                       agent=crew.agents[0], task=crew.tasks[0], crew=crew)
            if run_before_tool_call_hooks(call):
                assert value == "second"
                break
            call.tool_result = structured.invoke(call.tool_input)
            run_after_tool_call_hooks(call)
        crewai_event_bus.emit(crew, CrewKickoffCompletedEvent(
            crew_name="scope", output=CrewOutput(raw="done", tasks_output=[])))
        assert crewai_event_bus.flush(timeout=10)
        kv.runner.flush()
        assert bodies == ["first"]
        assert prompts == ["first"]
        steps = [s for b in sink.batches for s in b["steps"]]
        index = next(i for i, s in enumerate(steps) if s["kind"] == "step.gate")
        gate, action = steps[index:index + 2]
        assert action["kind"] == "step.resource"
        assert gate["properties"]["approved_run_id"] == action["action_id"]
        assert steps[-1]["kind"] == "task.error"
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("governed", [False, True])
def test_direct_kickoff_collects_final_block_but_wrapper_raises(listener_factory, governed):
    kv = Kyvvu(agent_id="recovery", api_key="", log_location="none", policies=[{
        "name": "no answer", "rule_type": "not", "severity": "critical",
        "enforcement_point": "step_execution", "params": {"condition": {
            "rule_type": "current_is", "params": {"kind": "step.message", "verb": "POST"},
        }},
    }])
    sink = BatchSink()
    kv.runner._exporters.append(sink)
    listener = listener_factory(kv)
    crew = _crew(ScriptedLLM(model="scripted", responses=["Final Answer: FORBIDDEN ANSWER"]))
    try:
        if governed:
            with pytest.raises(HookAborted):
                listener.kickoff(crew)
        else:
            result = crew.kickoff()
            assert "FORBIDDEN ANSWER" in str(result)
        assert crewai_event_bus.flush(timeout=10)
        kv.runner.flush()
        steps = [s for b in sink.batches for s in b["steps"]]
        assert steps[-1]["kind"] == "task.error"
        assert not any(s["kind"] == "task.end" for s in steps)
        assert listener.is_blocked
        assert listener.blocked_exception is not None
    finally:
        kv.runner.stop()


@pytest.mark.parametrize('exhausted', [False, True, 'invalid'])
def test_native_tool_mapping_budget_and_copied_payload(listener_factory, monkeypatch, exhausted, caplog):
    from unittest.mock import patch
    from kyvvu_templates import limits

    kv = Kyvvu(agent_id='mapping', api_key='', log_location='none', policies=[])
    crew, bodies = _tool_crew()
    listener_factory(kv)
    structured = crew.agents[0].tools[0].to_structured_tool()
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='mapping', inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': 'x' * 1_048_576},
                                   tool=structured, agent=crew.agents[0], task=crew.tasks[0], crew=crew)
        if exhausted:
            if exhausted == 'invalid':
                from kyvvu_templates import BehaviorTemplate
                original = BehaviorTemplate.match
                def match(template, context, **kwargs):
                    template = template.overlay({'format_version': 2, 'context': {
                        'invalid': {'$expr': 'int("echo unsafe")'},
                    }, 'rules': []})
                    return original(template, context, **kwargs)
                monkeypatch.setattr(BehaviorTemplate, 'match', match)
            else:
                monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
                monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
            refusal = run_before_tool_call_hooks(call)
            assert refusal
            assert bodies == []
            assert run_before_tool_call_hooks(call)
            assert ('invalid literal' if exhausted == 'invalid' else 'mapping failed') in caplog.text
        else:
            with patch.object(kv.runner, 'evaluate', wraps=kv.runner.evaluate) as evaluated:
                assert not run_before_tool_call_hooks(call)
            action = next(c.args[0] for c in evaluated.call_args_list if c.args[0].kind.value == 'step.resource')
            assert limits.data_size(action.input) < 65_536
            assert action.properties['template_truncation']
            call.tool_result = structured.invoke(call.tool_input)
            run_after_tool_call_hooks(call)
            assert bodies == ['x' * 1_048_576]
    finally:
        kv.runner.stop()
