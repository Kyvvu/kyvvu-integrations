"""Hook capture follows the engine's public handling of nested JSON."""

from __future__ import annotations

from typing import Any

from kyvvu_engine import capture_dict

from kyvvu_claude.mapper import map_tool_to_behavior


def test_deep_hook_input_matches_engine_capture() -> None:
    nested: dict[str, Any] = {"leaf": "present"}
    for _ in range(70):
        nested = {"child": nested}
    tool_input = {"command": "echo ok", "metadata": nested}

    behavior = map_tool_to_behavior("Bash", tool_input, task_id="task-1", seq=1)

    assert behavior.input == capture_dict(tool_input)
