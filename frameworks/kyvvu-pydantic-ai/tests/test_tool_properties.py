"""The same tool call has the same properties as in the other integrations."""
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.tool_properties import check_tool_properties
from test_factory_contract import host

PACKAGE = Path(__file__).resolve().parents[1]


def record(name, arguments):
    return host.replay({"input": {}, "context": {"call": {"tool_name": name, "args": arguments}}}, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("terminal", "command"), "file": ("read_file", "file_path"), "web": ("fetch_page", "url"),
    })
