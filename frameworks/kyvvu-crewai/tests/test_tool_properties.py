"""The same tool call has the same properties as in the other integrations."""
from pathlib import Path

from kyvvu_integration_tests.catalogue import template_path
from kyvvu_integration_tests.reference import crewai, crewai_registrations
from kyvvu_integration_tests.tool_properties import check_final_answer, check_tool_properties

PACKAGE = Path(__file__).resolve().parents[1]


def record(name, arguments):
    case = {"input": {"callback": "tool_usage_started"}, "context": {"name": name, "input": arguments}}
    with crewai_registrations():
        return crewai(case, template_path(PACKAGE))


def test_tool_properties():
    check_tool_properties(record, {
        "shell": ("terminal", "command"), "file": ("read_a_file", "file_path"), "web": ("read_website", "website_url"),
    })


def test_the_final_answer_goes_to_the_user():
    with crewai_registrations():
        check_final_answer(PACKAGE, crewai, "message_out")
