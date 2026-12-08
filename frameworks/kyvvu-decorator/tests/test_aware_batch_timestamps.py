"""decorator integration batches carry aware emission times without a conformance exception."""

from kyvvu_integration_tests.engine_source import engine_source
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter

from kyvvu import Kyvvu
from kyvvu.schemas import ActionKind
from kyvvu.schemas import Behavior

import test_aag_conformance as conformance


def test_sdk_exports_aware_timestamps_for_task_markers_and_actions() -> None:
    captured: list[dict[str, Any]] = []
    client = Kyvvu(
        agent_id="timestamp-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )
    client.start_task("timestamp-task")
    client.add_step(kind=ActionKind.step_exec, step_name="execute")
    client.end_task()

    assert {step["kind"] for step in captured} == {
        "task.start", "step.exec", "task.end",
    }
    for step in captured:
        assert "timestamp" in step
        assert datetime.fromisoformat(step["timestamp"].replace("Z", "+00:00")).utcoffset() is not None


def test_defaulted_emission_time_is_not_an_aag_difference() -> None:
    differences = yaml.safe_load(
        (engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag/allowed_differences.yaml")
        .read_text(encoding="utf-8")
    )
    assert "defaulted_timestamp" not in {entry["id"] for entry in differences}


def test_conformance_treats_defaulted_emission_time_as_conforming() -> None:
    _, vocabulary, _ = conformance._load_contract()
    source = Behavior(
        agent_id="agent", task_id="task", kind=ActionKind.task_start, step_name="start",
    )
    batch = conformance.Batch(
        "agent", "task", [source.model_dump(mode="json")], [source],
    )

    assert "defaulted_timestamp" not in conformance.DIFFERENCE_FIELDS
    assert "defaulted_timestamp" not in conformance._other_observed_differences(
        [batch], vocabulary,
    )
