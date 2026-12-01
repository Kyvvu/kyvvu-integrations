"""Claude tool arguments remain in input and are redacted when exported."""

from __future__ import annotations

import hashlib
import json
from typing import Any


from kyvvu_claude.mapper import make_llm_call_behavior, map_tool_to_behavior


def _summary(value: Any) -> dict[str, Any]:
    canonical = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    return {
        "redacted": True,
        "bytes": len(canonical),
        "sha256": hashlib.sha256(canonical).hexdigest(),
    }


def test_tool_arguments_appear_only_in_step_input() -> None:
    arguments = {
        "file_path": "/project/private.txt",
        "content": "PRIVATE_WRITE_CONTENT",
        "metadata": {"source": "user"},
    }

    step = map_tool_to_behavior("Write", arguments, "tool-task", 1)

    assert step.input == arguments
    assert "tool_input" not in step.properties


def test_model_proposed_tools_appear_in_output() -> None:
    step = make_llm_call_behavior(
        {"model": "claude-sonnet-4-6", "stop_reason": "tool_use", "tool_names": ["Read", "Bash"]},
        "model-task", 1,
    )

    assert step.output == {"stop_reason": "tool_use", "proposed_tools": ["Read", "Bash"]}
    assert "proposed_tools" not in step.properties
