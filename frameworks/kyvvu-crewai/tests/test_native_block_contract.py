"""A veto reaches CrewAI's caller and leaves a complete engine audit trail."""
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted
from crewai.tools import tool
from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu_engine import KyvvuSettings
from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.engine_source import engine_source

from test_real_crewai_block_quiet import _BLOCK_RESOURCE_WRITES, _tool_crew
from test_real_crewai_trace import BatchSink, ScriptedLLM, _crew


def test_governed_tool_block_is_native_and_never_returns_to_model(listener_factory):
    crew, executed = _tool_crew()
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[_BLOCK_RESOURCE_WRITES], log_location="none", incident_location="none",
    ))
    try:
        listener = listener_factory(kv)
        with pytest.raises(HookAborted) as caught:
            listener.kickoff(crew)
        assert isinstance(caught.value.__cause__, KyvvuBlockedError)
        assert executed == []
        assert crew.agents[0].llm.calls == 1
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("case", [
    "current_is/decisions.yaml", "any_of/decisions.yaml", "field_in_list/decisions.yaml",
    "field_matches_regex/decisions.yaml", "step_name_in_allowlist/decisions.yaml",
])
def test_blocked_kickoff_exports_error_and_preserves_policy_cause(listener_factory, case):
    root = Path(__file__).resolve().parents[3]
    policy = read_yaml(engine_source(root) / "conformance/policies" / case)["policy"]
    llm = ScriptedLLM(model="scripted", responses=["Final Answer: must not run"])
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[policy], log_location="none", incident_location="none",
    ))
    sink = BatchSink()
    kv.runner._exporters.append(sink)
    try:
        listener = listener_factory(kv)
        with pytest.raises(HookAborted, match=policy["name"]) as caught:
            listener.kickoff(_crew(llm))
        assert crewai_event_bus.flush(timeout=10)
        assert isinstance(caught.value.__cause__, KyvvuBlockedError)
        assert llm.calls == 0
        assert kv.active_task_ids == frozenset()
        assert [step["kind"] for batch in sink.batches for step in batch["steps"]] == [
            "task.start", "task.error",
        ]
    finally:
        kv.runner.stop()


def test_forbidden_model_prevents_the_model_that_would_select_a_tool(listener_factory):
    root = Path(__file__).resolve().parents[3]
    policy = read_yaml(engine_source(root) / "conformance/policies/not/decisions.yaml")["policy"]
    crew, executed = _tool_crew()
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[policy], log_location="none", incident_location="none",
    ))
    try:
        with pytest.raises(HookAborted) as caught:
            listener_factory(kv).kickoff(crew)
        assert isinstance(caught.value.__cause__, KyvvuBlockedError)
        assert executed == []
        assert crew.agents[0].llm.calls == 0
    finally:
        kv.runner.stop()


def test_policy_sees_model_input_beyond_preview_length(listener_factory):
    llm = ScriptedLLM(model="scripted", responses=["Final Answer: must not run"])
    crew = _crew(llm)
    crew.tasks[0].description = "x" * 4000 + "FORBIDDEN_INPUT"
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[{
            "name": "refuse forbidden input", "rule_type": "not",
            "params": {"condition": {"rule_type": "field_matches_regex", "params": {
                "field": "input.messages", "pattern": "FORBIDDEN_INPUT",
            }}}, "severity": "critical", "enforcement_point": "step_execution", "enabled": True,
        }], log_location="none", incident_location="none",
    ))
    try:
        with pytest.raises(HookAborted, match="refuse forbidden input"):
            listener_factory(kv).kickoff(crew)
        assert llm.calls == 0
    finally:
        kv.runner.stop()


def test_blocked_gate_raises_native_exception_at_the_gate_call(listener_factory):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[{
            "name": "no gates", "rule_type": "not", "params": {"condition": {
                "rule_type": "current_is", "params": {"kind": "step.gate"},
            }}, "severity": "critical", "enforcement_point": "step_execution", "enabled": True,
        }], log_location="none", incident_location="none",
    ))
    caught_at_gate = []
    listener = listener_factory(kv)

    @tool("review")
    def review() -> str:
        """Review the request."""
        try:
            listener.gate("review", decision="pass")
        except HookAborted as error:
            caught_at_gate.append(error)
            raise
        return "must not run"

    llm = ScriptedLLM(model="scripted", responses=[
        'Thought: review\nAction: review\nAction Input: {}', 'Final Answer: must not run',
    ])
    try:
        with pytest.raises(HookAborted, match="no gates"):
            listener.kickoff(_crew(llm, [review]))
        assert len(caught_at_gate) == 1
        assert isinstance(caught_at_gate[0].__cause__, KyvvuBlockedError)
        assert llm.calls == 1
    finally:
        kv.runner.stop()


def test_blocked_final_message_raises_native_exception(listener_factory):
    policy = {**_BLOCK_RESOURCE_WRITES, "name": "no outbound message", "params": {
        "condition": {"rule_type": "current_is", "params": {"kind": "step.message", "verb": "POST"}},
    }}
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[policy], log_location="none", incident_location="none",
    ))
    try:
        listener = listener_factory(kv)
        llm = ScriptedLLM(model="scripted", responses=["Final Answer: private answer"])
        with pytest.raises(HookAborted, match="no outbound message") as caught:
            listener.kickoff(_crew(llm))
        assert isinstance(caught.value.__cause__, KyvvuBlockedError)
        assert kv.active_task_ids == frozenset()
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("governed", [True, False])
@pytest.mark.parametrize("evicted", [True, False])
def test_an_answer_is_withheld_or_flagged_when_the_task_closed_early(
    listener_factory, monkeypatch, caplog, governed, evicted,
):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[_BLOCK_RESOURCE_WRITES], log_location="none", incident_location="none",
    ))
    answer = ScriptedLLM.call

    def close_then_answer(self, messages, **kwargs):
        kv.runner.sweep_stale_tasks(-1) if evicted else kv.end_task(*kv.active_task_ids)
        return answer(self, messages, **kwargs)

    monkeypatch.setattr(ScriptedLLM, "call", close_then_answer)
    crew = _crew(ScriptedLLM(model="scripted", responses=["Final Answer: private answer"]))
    try:
        listener = listener_factory(kv)
        if governed:
            with pytest.raises(KyvvuConfigError, match="not open in this client"):
                listener.kickoff(crew)
        else:
            crew.kickoff()
            assert crewai_event_bus.flush(timeout=10)
            assert ("was not checked" in caplog.text) is evicted
        assert not listener.owned_tasks and not listener._runs
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("governed", [True, False])
def test_a_swallowed_block_is_not_lost_when_the_task_is_evicted_as_it_closes(
    listener_factory, monkeypatch, caplog, governed,
):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[_BLOCK_RESOURCE_WRITES], log_location="none", incident_location="none",
    ))
    answer = ScriptedLLM.call

    def swallow_then_answer(self, messages, **kwargs):
        with pytest.raises(KyvvuBlockedError):
            kv.add_step("step.resource", verb="DELETE", task_id=next(iter(kv.active_task_ids)))
        return answer(self, messages, **kwargs)

    monkeypatch.setattr(ScriptedLLM, "call", swallow_then_answer)
    try:
        listener = listener_factory(kv)
        close = listener.safe_end_task

        def evicted_first(task_id, emit):
            kv.runner.sweep_stale_tasks(-1)
            close(task_id, emit)

        monkeypatch.setattr(listener, "safe_end_task", evicted_first)
        crew = _crew(ScriptedLLM(model="scripted", responses=["Final Answer: private answer"]))
        if governed:
            with pytest.raises(KyvvuConfigError, match="its answer is withheld"):
                listener.kickoff(crew)
        else:
            crew.kickoff()
            assert crewai_event_bus.flush(timeout=10)
            assert "expired before the crew finished" in caplog.text
    finally:
        kv.runner.stop()


def test_a_close_that_fails_while_the_task_is_open_keeps_the_answer(listener_factory, monkeypatch):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[_BLOCK_RESOURCE_WRITES], log_location="none", incident_location="none",
    ))
    try:
        listener = listener_factory(kv)
        monkeypatch.setattr(listener, "emit_task_end", MagicMock(side_effect=OSError))
        result = listener.kickoff(_crew(ScriptedLLM(model="scripted", responses=["Final Answer: answer"])))
        assert str(result) == "answer"
        assert len(kv.active_task_ids) == 1
    finally:
        kv.runner.stop()


def test_a_normal_direct_kickoff_does_not_warn_about_an_expired_task(listener_factory, caplog):
    kv = Kyvvu(agent_id="agent", settings=KyvvuSettings(
        policies=[_BLOCK_RESOURCE_WRITES], log_location="none", incident_location="none",
    ))
    try:
        listener_factory(kv)
        _crew(ScriptedLLM(model="scripted", responses=["Final Answer: answer"])).kickoff()
        assert crewai_event_bus.flush(timeout=10)
        assert "expired" not in caplog.text
        assert not kv.active_task_ids
    finally:
        kv.runner.stop()
