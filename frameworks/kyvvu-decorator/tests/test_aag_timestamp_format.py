"""The AAG conformance check validates timestamps, not just their presence."""

from __future__ import annotations

from kyvvu_integration_tests.engine_source import engine_source

import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = engine_source(Path(__file__).resolve().parents[3]) / "conformance" / "aag" / "action.schema.json"


def _action(timestamp: str) -> dict[str, object]:
    return {
        "agent_id": "agent-1", "task_id": "task-1", "timestamp": timestamp,
        "step_name": "start", "kind": "task.start",
    }


def test_conformance_schema_rejects_a_timestamp_that_is_not_rfc3339() -> None:
    """Without rfc3339-validator, jsonschema silently skips `format: date-time`."""
    assert "date-time" in FormatChecker().checkers
    validator = Draft202012Validator(json.loads(SCHEMA.read_text()), format_checker=FormatChecker())

    assert not list(validator.iter_errors(_action("2026-10-14T10:00:00Z")))
    assert list(validator.iter_errors(_action("not-a-date")))
    assert list(validator.iter_errors(_action("2026-10-14 10:00")))
