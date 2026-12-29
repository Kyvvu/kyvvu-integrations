"""What the shipped example does with tool calls as the CrewAI listener records them."""
from importlib.resources import files
from pathlib import Path
from typing import Any

from kyvvu_integration_tests.shipped_manifests import APPROVAL, decisions

PACKAGE = Path(str(files("kyvvu_crewai")))
TEMPLATE = PACKAGE / "templates" / "crewai.template.yaml"


def call(tool: str, **arguments: Any) -> dict[str, Any]:
    return {"event": "tool_usage_started", "name": tool, "input": arguments}


def test_the_example() -> None:
    calls = [call("get_order", id="1"), call("delete_customer", id="1"), call("code_interpreter", code="print(1)")]
    manifest = PACKAGE / "manifests" / "example.yaml"
    assert decisions(manifest, TEMPLATE, calls) == [
        ("allow", set()), ("block", {"Deleting needs an approval"}), ("block", {"Running code needs an approval"}),
    ]
    assert decisions(manifest, TEMPLATE, [APPROVAL, *calls]) == [("allow", set())] * 3
