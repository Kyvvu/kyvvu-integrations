"""A hook event's values are coerced to I-JSON, so recording never fails a tool call."""

from __future__ import annotations

import json

from kyvvu_engine._ijson import to_ijson

from kyvvu_claude.mapper import map_tool_to_behavior


def test_tool_input_beyond_ijson_is_coerced_not_refused() -> None:
    # Python's JSON parser admits NaN/Infinity tokens, huge integers and lone
    # surrogate escapes; the engine refuses all of them.
    tool_input = json.loads(
        '{"command": "echo \\ud800", "timeout": NaN, "limit": Infinity, "id": 18446744073709551616}'
    )
    behavior = map_tool_to_behavior(
        "Bash", tool_input, task_id="t1", seq=1, tool_output="ok \udfff",
    )
    assert behavior.input == {
        "command": "echo �", "timeout": "NaN", "limit": "Infinity",
        "id": "18446744073709551616",
    }
    assert behavior.output == {"raw": "ok �"}
    to_ijson(behavior.properties)


def test_nested_hook_input_preserves_long_strings_and_ijson_values() -> None:
    long_text = "x" * 5000
    tool_input = json.loads(
        '{"nested": {"text": "' + long_text + '", "score": NaN, '
        '"limit": Infinity, "id": 18446744073709551616, "name": "\\ud800"}}'
    )

    behavior = map_tool_to_behavior("Bash", tool_input, task_id="task-1", seq=1)

    assert behavior.input is not None
    assert behavior.input["nested"]["score"] == "NaN"
    assert behavior.input["nested"]["limit"] == "Infinity"
    assert behavior.input["nested"]["id"] == "18446744073709551616"
    assert behavior.input["nested"]["name"] == "�"
    assert behavior.input["nested"]["text"] == long_text
