"""CrewAI events all reach the engine's HTTP trace exporter."""
import sys
from pathlib import Path

import pytest
from crewai.events import CrewKickoffCompletedEvent, CrewKickoffStartedEvent

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from conformance.trace_privacy import AGENT_ID, MARKER, TracePlatform
from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener


@pytest.mark.parametrize('full', [False, True])
def test_crewai_trace_privacy(event_bus, monkeypatch, tmp_path, full):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, full)
        kv = Kyvvu(agent_id=AGENT_ID)
        KyvvuCrewAIListener(kv)
        try:
            event_bus.emit(CrewKickoffStartedEvent(crew_name='Privacy crew', inputs={'prompt': MARKER}))
            event_bus.emit(CrewKickoffCompletedEvent(crew_name='Privacy crew', output=MARKER))
            assert kv.runner.flush()
            platform.assert_trace(full=full, kinds=['task.start', 'step.message', 'step.message', 'task.end'])
        finally:
            kv.runner.stop()


def test_developer_tool_name_survives_private_trace(event_bus, monkeypatch, tmp_path):
    from crewai.events import ToolUsageFinishedEvent, ToolUsageStartedEvent
    from kyvvu_engine import Behavior

    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        kv = Kyvvu(agent_id=AGENT_ID)
        KyvvuCrewAIListener(kv)
        try:
            event_bus.emit(CrewKickoffStartedEvent(crew_name="Privacy crew", inputs={}))
            task_id = kv.current_task_id
            event_bus.emit(ToolUsageStartedEvent(tool_name="read_faq", event_id="read"))
            event_bus.emit(ToolUsageFinishedEvent(tool_name="read_faq", started_event_id="read", output=MARKER))
            kv.runner.record(Behavior(agent_id=AGENT_ID, task_id=task_id, kind="step.unknown",
                                      step_name=MARKER, action_id="input-derived", output={}))
            event_bus.emit(CrewKickoffCompletedEvent(crew_name="Privacy crew", output=MARKER))
            assert kv.runner.flush()
            names = [step["step_name"] for batch in platform.batches for step in batch["steps"]]
            assert "read_faq" in names
            assert MARKER not in names
        finally:
            kv.runner.stop()
