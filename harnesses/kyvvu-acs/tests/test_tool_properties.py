"""The same tool call has the same properties as in the other integrations."""
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.reference import acs
from kyvvu_integration_tests.tool_properties import check_final_answer, check_tool_properties

PACKAGE = Path(__file__).resolve().parents[1]


def record(name, arguments):
    payload = {"tool": {"name": name}, "arguments": {key: {"value": value} for key, value in arguments.items()}}
    return acs({"input": {"method": "steps/toolCallRequest", "payload": payload}}, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("Bash", "command"), "file": ("Read", "file_path"), "web": ("WebFetch", "url"),
    }, web_host="example.test")


def test_the_final_answer_goes_to_the_user():
    check_final_answer(PACKAGE, acs, "agent_response")
