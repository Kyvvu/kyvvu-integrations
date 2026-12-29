"""``properties.tags`` of a tool call holds the tags of the tool, never the tags of its run."""
import pytest
from kyvvu_integration_tests.enforcement import check_tool_tags

GRAPH = False
STATED = {"kyvvu": {"tags": ["stated"]}}
RUN_TAGS = {"tags": ["run"]}
RUN_METADATA = {"metadata": {"kyvvu": {"tags": ["run"]}}}


@pytest.mark.parametrize("async_call", [False, True], ids=["invoke", "ainvoke"])
@pytest.mark.parametrize("run", [{}, RUN_TAGS, RUN_METADATA], ids=["plain-run", "run-tags", "run-metadata"])
@pytest.mark.parametrize(("own", "metadata", "expected"), [
    (None, None, None),
    (["own"], None, ["own"]),
    (["own"], {"kyvvu": {"target": {"system": "crm"}}}, ["own"]),
    (None, STATED, ["stated"]),
    (["own"], STATED, ["stated"]),
], ids=["no-tags", "tags", "other-metadata", "metadata", "both"])
def test_only_the_tags_of_the_tool(async_call, run, own, metadata, expected):
    check_tool_tags(GRAPH, async_call, own, metadata, run, expected)
