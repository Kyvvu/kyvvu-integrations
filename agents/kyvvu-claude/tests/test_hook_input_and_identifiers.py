"""Hook history retains the input and stable identifiers of a tool call."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from kyvvu_engine import compliant_action_id
from kyvvu_engine._identifiers import check_action_id

from kyvvu_claude import session_handlers as hooks

from .test_action_id_history import _start_governed_session


@pytest.mark.parametrize(
    ("tool_name", "tool_use_id", "expected_name", "expected_id"),
    [
        pytest.param(
            "custom\x01tool", "tool use/1", "custom�tool",
            "x-" + hashlib.sha256(b"tool use/1").hexdigest()[:32],
            id="control-character-name-and-invalid-id",
        ),
        pytest.param("Read", "toolu_01ABC", "Read", "toolu_01ABC", id="valid-id"),
        pytest.param("m" * 300, None, "m" * 254 + "…", None, id="long-name-and-missing-id"),
        pytest.param("", "", "step.unknown", None, id="empty-name-and-id"),
        pytest.param(None, None, "step.unknown", None, id="null-name-and-missing-id"),
    ],
)
def test_hook_records_whole_input_with_compliant_tool_identifiers(
    tmp_config_dir: Path, bind_scripted_serve, tool_name: str | None, tool_use_id: str | None,
    expected_name: str, expected_id: str | None,
) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "capture-session")
    command = "x" * 5000
    event: dict[str, Any] = {
        "hook_event_name": "PreToolUse",
        "session_id": "capture-session",
        "tool_name": tool_name,
        "tool_input": {"command": command},
    }
    if tool_use_id is not None:
        event["tool_use_id"] = tool_use_id
    hooks.handle_pre_tool_use(event, config_dir=tmp_config_dir)

    assert serve.evaluated, "the intent was evaluated on the serve"
    recorded = serve.evaluated[-1]
    assert recorded["step_name"] == expected_name
    if expected_id is None:
        assert check_action_id(recorded["action_id"]) == recorded["action_id"]
        assert recorded["action_id"] != compliant_action_id(tool_use_id)
    else:
        assert recorded["action_id"] == expected_id
    assert recorded["input"]["command"] == command
