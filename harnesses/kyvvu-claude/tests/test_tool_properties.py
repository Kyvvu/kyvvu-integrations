"""The same tool call has the same properties as in the other integrations."""
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.reference import claude
from kyvvu_integration_tests.tool_properties import check_tool_properties

PACKAGE = Path(__file__).resolve().parents[1]


def record(name, arguments):
    return claude({"input": {"tool_name": name, "tool_input": arguments}}, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("Bash", "command"), "file": ("Read", "file_path"), "web": ("WebFetch", "url"),
    })
