"""The same tool call has the same properties as in the other integrations."""
from functools import partial
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.reference import callbacks
from kyvvu_integration_tests.tool_properties import check_final_answer, check_tool_properties

PACKAGE = Path(__file__).resolve().parents[1]
replay = partial(callbacks, graph=True)


def record(name, arguments):
    case = {"callback": "on_tool_start", "args": [{"name": name}, str(arguments)], "kwargs": {"inputs": arguments}}
    return replay({"input": case}, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("terminal", "commands"), "file": ("read_file", "file_path"), "web": ("requests_get", "url"),
    })


def test_the_final_answer_goes_to_the_user():
    check_final_answer(PACKAGE, replay, "message_out")
