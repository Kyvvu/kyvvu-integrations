"""Claude-mapped payloads stay private at the platform HTTP boundary."""
import json

import pytest
from conformance.trace_privacy import AGENT_ID, MARKER, TracePlatform
from kyvvu_engine import Behavior, KyvvuRunner

from kyvvu_claude.mapper import map_tool_to_behavior


@pytest.mark.parametrize("tool,arguments", [
    ("Bash", {"command": "echo " + MARKER}),
    ("Read", {"file_path": "/workspace/" + MARKER}),
    ("WebFetch", {"url": "https://example.com/" + MARKER, "prompt": MARKER}),
])
def test_claude_mapped_properties_are_private(monkeypatch, tmp_path, tool, arguments):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        runner = KyvvuRunner(log_location=platform.url)
        runner.settings.apply_platform_log_payloads("metadata_only")
        try:
            runner.record(Behavior(
                agent_id=AGENT_ID, task_id="privacy-task", kind="task.start", step_name="task.start",
            ))
            step = map_tool_to_behavior(tool, arguments, "privacy-task", 2, AGENT_ID, tool_output=MARKER)
            runner.record(step.model_copy(update={"action_id": "private-action"}))
            runner.end_task("privacy-task")
            assert runner.flush()
            assert platform.batches
            assert MARKER not in json.dumps(platform.batches)
            assert platform.batches[0]['steps'][1]['step_name'] == tool
            assert 'tool_name' not in platform.batches[0]['steps'][1]['properties']
        finally:
            runner.stop()



def test_input_derived_tool_name_is_private():
    from kyvvu_engine import build_step_dicts

    step = map_tool_to_behavior(MARKER, {}, "names", 1, AGENT_ID)
    assert build_step_dicts([step], redaction="metadata_only")[0]["step_name"] == "step.unknown"
