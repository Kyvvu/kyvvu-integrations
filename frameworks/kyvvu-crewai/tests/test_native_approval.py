"""CrewAI's own hook prompt supplies the human gate answer."""
import pytest
from crewai.hooks import register_before_tool_call_hook, ToolCallHookContext, HookAborted
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings

from test_real_crewai_block_quiet import _tool_crew, _BLOCK_RESOURCE_WRITES
from test_real_crewai_trace import BatchSink


@pytest.mark.parametrize("answer", ["approve", "deny", "", "some feedback"])
def test_native_tool_approval_records_only_explicit_permission(listener_factory, monkeypatch, answer):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[{
            "name": "approve writes", "rule_type": "step_requires_gate", "params": {
                "target_kinds": ["step.resource"], "target_verb": "DELETE", "gate_kind": "human",
            }, "severity": "critical", "enforcement_point": "step_execution", "enabled": True,
        }], log_location="none", incident_location="none",
    ))
    crew, executed = _tool_crew()
    sink = BatchSink()
    kv.runner._exporters.append(sink)
    prompts = []
    completed_gates = []
    pending_gates = []
    record = kv.runner.record
    evaluate = kv.runner._engine.evaluate

    def recorded(action, context=None):
        if action.kind.value == "step.gate":
            completed_gates.append(action)
        return record(action, context)

    def evaluated(action, context=None):
        if action.kind.value == "step.gate":
            pending_gates.append(action)
        return evaluate(action, context)

    monkeypatch.setattr(kv.runner, "record", recorded)
    monkeypatch.setattr(kv.runner._engine, "evaluate", evaluated)

    def approve(call):
        listener.approval(call, "Allow this deletion?", name="approve_deletion")

    # CrewAI calls hooks in registration order. Approval precedes the tool's
    # governance hook, so the engine can see the completed human decision.
    register_before_tool_call_hook(approve)
    listener = listener_factory(kv)
    native_prompt = ToolCallHookContext.request_human_input

    def prompt(call, **kwargs):
        prompts.append(kwargs["prompt"])
        assert executed == []
        assert completed_gates == []
        assert len(pending_gates) == 1
        assert pending_gates[0].output is None
        return native_prompt(call, **kwargs)

    monkeypatch.setattr(ToolCallHookContext, "request_human_input", prompt)
    monkeypatch.setattr("builtins.input", lambda: answer)
    try:
        if answer == "approve":
            listener.kickoff(crew)
            assert executed == ["important"]
        else:
            with pytest.raises(HookAborted, match="approval denied"):
                listener.kickoff(crew)
            assert executed == []
            assert crew.agents[0].llm.calls == 1
        assert prompts == ["Allow this deletion?"]
        [gate] = [s for b in sink.batches for s in b["steps"] if s["kind"] == "step.gate"]
        assert gate["step_name"] == "approve_deletion"
        assert gate["properties"]["kind"] == "human"
        assert gate["output"]["decision"] == ("pass" if answer == "approve" else "deny")
    finally:
        kv.runner.stop()


def test_warning_is_visible_and_allows_the_tool_without_approval(listener_factory):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[{**_BLOCK_RESOURCE_WRITES, "severity": "medium"}],
        log_location="none", incident_location="none",
    ))
    crew, executed = _tool_crew()
    try:
        listener = listener_factory(kv)
        with pytest.warns(UserWarning, match="Policy warning on 'delete_record'"):
            listener.kickoff(crew)
        assert executed == ["important"]
    finally:
        kv.runner.stop()
