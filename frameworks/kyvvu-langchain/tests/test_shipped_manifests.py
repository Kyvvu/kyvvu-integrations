"""What the shipped manifests do with real LangChain tools."""
from __future__ import annotations

from importlib.resources import files
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import StructuredTool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.templates import load
from kyvvu_langchain import KyvvuLangChainHandler

MANIFESTS = files("kyvvu_langchain") / "manifests"
#: The rule that the README shows: it labels a tool as one that reads personal data.
LABEL = {"format_version": 2, "rules": [{
    "id": "customer_data",
    "match": {"event": "on_tool_start", "name_pattern": "^read_customer$"},
    "behavior": {"kind": "step.resource", "verb": "GET", "step_name": "{{ name }}",
                 "properties": {"data": {"classification": "pii"}}},
}]}


def run(manifest: str, *calls: tuple[str, dict[str, Any]], approve: bool = False) -> tuple[list[str], str]:
    """Run the calls in one chain. Return the tools whose body ran, and the policy that blocked."""
    ran: list[str] = []
    kv = Kyvvu(api_key="", agent_id="manifests", log_location="none",
               policy_file=str(MANIFESTS / manifest))
    handler = KyvvuLangChainHandler(kv, template=load("langchain").overlay(LABEL, extend=True))

    def chain(_: None, config: RunnableConfig) -> None:
        if approve:
            kv.add_step("step.gate", "approval", properties={"kind": "human"}, output={"decision": "pass"})
        for name, arguments in calls:
            StructuredTool(
                name=name, description="Run.", func=lambda _name=name, **values: ran.append(_name),
                args_schema={"type": "object", "properties": {key: {} for key in arguments}},
            ).invoke(arguments, config=config)

    try:
        RunnableLambda(chain).invoke(None, config={"callbacks": [handler]})
    except KyvvuBlockedError as error:
        return ran, next(policy.name for policy in error.result.policies if policy.violated)
    finally:
        kv.runner.stop()
    return ran, ""


READ, SEND = ("read_customer", {"id": "1"}), ("send_email", {"to": "a@example.com"})
DELETE, CODE = ("delete_customer", {"id": "1"}), ("terminal", {"commands": "ls"})


@pytest.mark.parametrize(("calls", "ran", "policy"), [
    ([("get_order", {"id": "1"}), SEND], ["get_order", "send_email"], ""),
    ([DELETE], [], "Deleting needs an approval"),
    ([CODE], [], "Running code needs an approval"),
    ([("python_repl", {"code": "1"})], [], "Running code needs an approval"),
    ([("sql_db_query", {"query": "SELECT 1"})], ["sql_db_query"], ""),
    ([("sql_db_query", {"query": "DROP TABLE customers"})], [], "Deleting needs an approval"),
    ([READ, SEND], ["read_customer"], "No sending or creating after reading personal data"),
])
def test_the_example(calls, ran, policy):
    assert run("example.yaml", *calls) == (ran, policy)


def test_the_example_after_an_approval():
    assert run("example.yaml", DELETE, CODE, approve=True) == (["delete_customer", "terminal"], "")


def test_the_example_warns_on_many_tool_calls():
    with pytest.warns(UserWarning, match="get_order"):
        assert len(run("example.yaml", *[("get_order", {"id": str(i)}) for i in range(26)])[0]) == 26


def sql(statement: str) -> tuple[str, dict[str, Any]]:
    return "sql_db_query", {"query": statement}


@pytest.mark.parametrize(("statement", "policy"), [
    ("DROP TABLE customers", "No DROP, TRUNCATE or ALTER"),
    ("SELECT 1;\nDROP\nTABLE customers", "No DROP, TRUNCATE or ALTER"),
    ("truncate customers", "No DROP, TRUNCATE or ALTER"),
    ('ALTER TABLE "customers" ADD x int', "No DROP, TRUNCATE or ALTER"),
    ("DELETE FROM customers", "No DELETE or UPDATE without WHERE"),
    ("update customers\nset name = 'x'", "No DELETE or UPDATE without WHERE"),
])
def test_the_sql_agent_never_runs_these(statement, policy):
    assert run("sql-agent.yaml", sql(statement), approve=True) == ([], policy)


@pytest.mark.parametrize(("statement", "policy"), [
    ("INSERT INTO customers VALUES (1)", "Inserting needs an approval"),
    ("UPDATE customers SET name = 'x' WHERE id = 1", "Updating needs an approval"),
    ("DELETE FROM customers\nWHERE id = 1", "Deleting needs an approval"),
])
def test_the_sql_agent_asks_for_an_approval(statement, policy):
    assert run("sql-agent.yaml", sql(statement)) == ([], policy)
    assert run("sql-agent.yaml", sql(statement), approve=True) == (["sql_db_query"], "")


def test_the_sql_agent_reads_freely():
    calls = [("sql_db_list_tables", {}), ("sql_db_query_checker", {"query": "DROP TABLE x"}), sql("SELECT * FROM t")]
    assert run("sql-agent.yaml", *calls) == ([name for name, _ in calls], "")
