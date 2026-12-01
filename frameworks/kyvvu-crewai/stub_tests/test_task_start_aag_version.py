"""CrewAI kickoff batches declare the pinned AAG version on task.start."""

from kyvvu_integration_tests.engine_source import engine_source
import json
from pathlib import Path
from unittest.mock import MagicMock

from crewai.events import CrewKickoffCompletedEvent, CrewKickoffStartedEvent  # type: ignore[import-untyped]

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine import KyvvuSettings


PIN = engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag/pin.json"


def test_crew_kickoff_batch_declares_the_pinned_aag_version(event_bus) -> None:
    expected = json.loads(PIN.read_text())["version"]
    kv = Kyvvu(
        agent_id="crewai-version-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    sink = MagicMock()
    sink.runs_inline = True
    sink.export_task.return_value = True
    kv.runner._exporters.append(sink)
    KyvvuCrewAIListener(kv)

    event_bus.emit(CrewKickoffStartedEvent(crew_name="versioned-crew"))
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="versioned-crew", output="done"))

    sink.export_task.assert_called_once()
    steps = sink.export_task.call_args.args[2]
    starts = [step for step in steps if step["kind"] == "task.start"]
    assert len(starts) == 1
    assert starts[0]["aag_version"] == expected
