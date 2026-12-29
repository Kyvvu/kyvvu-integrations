"""A tool states its own verb and kind in ``metadata["kyvvu"]``; they win over the tool's name."""
import pytest
from kyvvu_integration_tests.enforcement import (
    check_declaration_without_tool, check_declared_delete_is_gated, check_declared_step, check_unknown_declaration,
)

GRAPH = False
both_modes = pytest.mark.parametrize("async_call", [False, True], ids=["invoke", "ainvoke"])


@both_modes
@pytest.mark.parametrize(("name", "declared", "expected"), [
    ("customer_tool", None, ("step.resource", "POST")),
    ("customer_tool", {"verb": "DELETE"}, ("step.resource", "DELETE")),
    ("customer_tool", {"verb": "GET"}, ("step.resource", "GET")),
    ("customer_tool", {"kind": "step.message", "verb": "POST"}, ("step.message", "POST")),
    ("customer_tool", {"kind": "step.exec"}, ("step.exec", None)),
    ("customer_tool", {"target": {"system": "crm"}}, ("step.resource", "POST")),
], ids=["nothing", "delete", "get", "message", "exec", "other-keys"])
def test_metadata_alone(async_call, name, declared, expected):
    check_declared_step(GRAPH, async_call, name, declared, expected)


@both_modes
@pytest.mark.parametrize(("name", "declared", "expected"), [
    ("delete_customer", {"verb": "GET"}, ("step.resource", "GET")),
    ("lookup_customer", {"verb": "DELETE"}, ("step.resource", "DELETE")),
    ("lookup_customer", {"kind": "step.credential"}, ("step.credential", "GET")),
    ("terminal", {"kind": "step.resource", "verb": "GET"}, ("step.resource", "GET")),
    ("terminal", {"verb": "DELETE"}, ("step.resource", "DELETE")),
    ("sql_db_query", {"verb": "PATCH"}, ("step.resource", "PATCH")),
    ("write_todos", {"kind": "step.resource"}, ("step.resource", "POST")),
], ids=["write-name-get", "read-name-delete", "kind-only", "exec-name-resource", "exec-name-verb", "sql", "todos"])
def test_metadata_wins_over_the_name_rule(async_call, name, declared, expected):
    check_declared_step(GRAPH, async_call, name, declared, expected)


@both_modes
def test_a_write_tool_of_the_client_is_never_a_get(async_call):
    check_declared_step(
        GRAPH, async_call, "customer_tool", {"verb": "GET"}, ("step.resource", "POST"), write_tools=["customer_tool"],
    )
    check_declared_step(
        GRAPH, async_call, "customer_tool", {"verb": "DELETE"}, ("step.resource", "DELETE"),
        write_tools=["customer_tool"],
    )


@both_modes
def test_a_stated_delete_is_blocked_by_a_gate_policy(async_call):
    check_declared_delete_is_gated(GRAPH, async_call)


@both_modes
@pytest.mark.parametrize(("declared", "allowed"), [
    ({"verb": "REMOVE"}, ("GET", "POST", "PATCH", "DELETE")),
    ({"verb": "delete"}, ("GET", "POST", "PATCH", "DELETE")),
    ({"verb": 1}, ("GET", "POST", "PATCH", "DELETE")),
    ({"kind": "step.gate"}, ("step.resource", "step.message", "step.self", "step.credential", "step.exec")),
    ({"kind": "task.start"}, ("step.resource", "step.message", "step.self", "step.credential", "step.exec")),
    ({"kind": "step.exec", "verb": "DELETE"}, ("no verb",)),
    ({"kind": "step.message", "verb": "DELETE"}, ("GET", "POST")),
], ids=["verb", "lower-case", "not-text", "gate", "boundary", "exec-with-verb", "message-delete"])
def test_an_unknown_verb_or_kind_is_refused(async_call, declared, allowed):
    check_unknown_declaration(GRAPH, async_call, declared, *allowed)


@both_modes
@pytest.mark.parametrize(("declared", "expected"), [
    (None, ("step.resource", "POST")),
    ({"verb": "DELETE"}, ("step.resource", "DELETE")),
    ({"target": {"system": "crm"}}, ("step.resource", "POST")),
], ids=["no-metadata", "own-verb", "other-keys"])
def test_a_verb_from_a_run_config_does_not_count(async_call, declared, expected):
    check_declared_step(
        GRAPH, async_call, "customer_tool", declared, expected,
        run_metadata={"kyvvu": {"verb": "GET", "kind": "step.self"}},
    )


@both_modes
def test_a_kind_that_does_not_take_the_verb_of_the_name_is_refused(async_call):
    check_unknown_declaration(GRAPH, async_call, {"kind": "step.message"}, "GET, POST", name="delete_note")


@pytest.mark.parametrize("run", [
    {"metadata": {"kyvvu": {"verb": "GET"}}},
    {"metadata": {"kyvvu": {"tags": ["pii"]}}},
    {"tags": ["seq:step:1", "pii"]},
], ids=["verb", "stated-tags", "tags"])
def test_a_declaration_without_its_tool_is_refused(run):
    check_declaration_without_tool(GRAPH, **run)
