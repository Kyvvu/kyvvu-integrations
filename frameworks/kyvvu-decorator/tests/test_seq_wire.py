# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""decorator integration trace batches expose assigned ordinals as seq."""

from __future__ import annotations

from kyvvu_integration_tests.engine_source import engine_source

from pathlib import Path
from typing import Any

import yaml
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter

from kyvvu import Kyvvu
from kyvvu.schemas import ActionKind


def test_decorated_and_manual_steps_export_seq_without_step() -> None:
    captured: list[dict[str, Any]] = []
    client = Kyvvu(
        agent_id="sequence-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )
    client.start_task("sequence-task")

    @client.step(kind=ActionKind.step_model, step_name="generate")
    def generate() -> str:
        return "done"

    assert generate() == "done"
    client.add_step(kind=ActionKind.step_exec, step_name="run_command")
    client.end_task()

    assert [step["seq"] for step in captured] == list(range(1, len(captured) + 1))
    assert all("step" not in step for step in captured)


def test_aag_conformance_needs_no_sequence_field_exception() -> None:
    differences_path = (
        engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag/allowed_differences.yaml"
    )
    differences = yaml.safe_load(differences_path.read_text(encoding="utf-8"))

    assert "step_sequence_field" not in {entry["id"] for entry in differences}
