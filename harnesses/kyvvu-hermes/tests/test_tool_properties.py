"""The same tool call has the same properties as in the other integrations."""
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.tool_properties import check_tool_properties

from tests.support import replay

PACKAGE = Path(__file__).resolve().parents[1]


def record(name, arguments):
    call = {"tool_name": name, "args": arguments, "session_id": "s", "task_id": "t", "tool_call_id": "call-1",
            "turn_id": "turn-1", "api_request_id": "request-1"}
    return replay({"input": {"events": [
        {"event": "on_session_start", "data": {"session_id": "s", "model": "local-model", "platform": "cli"}},
        {"event": "pre_tool_call", "data": call, "approval": {"available": True, "reason": ""}},
    ]}}, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("terminal", "command"), "file": ("read_file", "path"), "web": ("web_extract", "url"),
    })
