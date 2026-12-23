"""What the built-in template records for LangChain's tools and models."""
from __future__ import annotations

from contextlib import nullcontext
from importlib.resources import files
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.callbacks import CallbackManager
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, Generation, LLMResult
from langchain_core.tools import StructuredTool
from pydantic import create_model

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError, default_template
from kyvvu_integration_tests.recovery import Sink
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_templates import BehaviorTemplate

EXAMPLE = files("kyvvu_langchain") / "manifests" / "example.yaml"
STEP: dict[str, Any] = {"severity": "critical", "enforcement_point": "step_execution"}
DEFAULT = {"name": "allow", "rule_type": "execution_max_steps", "params": {"kind": "step.gate", "max_steps": 9}, **STEP}


class Trace:
    """One open task of a real client, and the steps it records."""

    def __init__(
        self, *policies: dict[str, Any], template: Any = default_template,
        handler_type: Any = KyvvuLangChainHandler, **options: Any,
    ) -> None:
        options.setdefault("policies", list(policies) or [DEFAULT])
        self.kv = Kyvvu(api_key="", agent_id="mapping", log_location="none", **options)
        self.sink = Sink()
        self.kv.runner._exporters.append(self.sink)
        continues = {} if handler_type is KyvvuLangChainHandler else {"can_continue": False}
        self.handler = handler_type(self.kv, template, **continues)
        self.root = uuid4()
        self.handler.on_chain_start({}, {}, run_id=self.root)

    def tool(self, name: str, args: Any = None, metadata: Any = None) -> None:
        run = uuid4()
        self.handler.on_tool_start(
            {"name": name}, str(args or ""), run_id=run, parent_run_id=self.root,
            inputs=args if isinstance(args, dict) else None, metadata=metadata,
        )
        self.handler.on_tool_end("ok", run_id=run)

    def model(self, result: LLMResult) -> None:
        run = uuid4()
        self.handler.on_chat_model_start({"name": "model"}, [[]], run_id=run, parent_run_id=self.root)
        self.handler.on_llm_end(result, run_id=run)

    def steps(self) -> list[dict[str, Any]]:
        """Close the task and return its steps between the user input and the answer."""
        self.handler.on_chain_end({}, run_id=self.root)
        self.kv.runner.flush()
        return [step for step in self.sink.steps if step["kind"] not in ("task.start", "task.end", "step.message")]


@pytest.fixture
def trace() -> Any:
    opened: list[Trace] = []

    def build(*policies: dict[str, Any], **options: Any) -> Trace:
        opened.append(Trace(*policies, **options))
        return opened[-1]

    yield build
    for item in opened:
        item.kv.runner.stop()


def recorded(trace: Trace, name: str, args: Any = None, metadata: Any = None) -> dict[str, Any]:
    trace.tool(name, args, metadata)
    (step,) = trace.steps()
    return step


# -- Code -------------------------------------------------------------------------


@pytest.mark.parametrize(("name", "args", "command"), [
    ("terminal", {"commands": "ls"}, "ls"),
    ("shell", {"command": "ls"}, "ls"),
    ("Python_REPL", "print(1)", "print(1)"),
    ("python_repl_ast", {"query": "print(1)"}, "print(1)"),
    ("execute", {"command": "ls"}, "ls"),
    ("code_interpreter", {"code": "print(1)"}, "print(1)"),
    ("run_command", {"command": "ls"}, "ls"),
])
def test_a_code_tool_is_an_execution_with_its_command(trace, name, args, command):
    step = recorded(trace(), name, args)
    assert (step["kind"], step.get("verb"), step["properties"]["command"]) == ("step.exec", None, command)


@pytest.mark.parametrize("name", ["search_python_docs", "run_query", "execute_trade", "get_terminal_status", "report"])
def test_a_tool_with_a_similar_name_is_not_an_execution(trace, name):
    assert recorded(trace(), name)["kind"] == "step.resource"


# -- SQL --------------------------------------------------------------------------


@pytest.mark.parametrize(("query", "verb"), [
    ("SELECT * FROM customers", "GET"),
    ("  with x as (select 1) select * from x", "GET"),
    ("DROP TABLE customers", "DELETE"),
    ("SELECT 1; DELETE FROM customers", "DELETE"),
    ("WITH x AS (DELETE FROM customers RETURNING *) SELECT * FROM x", "DELETE"),
    ("SELECT 1 /*!50000 ; TRUNCATE customers */", "DELETE"),
    ("UPDATE customers SET name = 'x'", "PATCH"),
    ("INSERT INTO customers VALUES (1)", "POST"),
    ("SELECT * INTO backup FROM customers", "POST"),
    # A column name is not a write word; a string that holds one is, to be safe.
    ("SELECT updated_at, deleted FROM customers", "GET"),
    ("SELECT * FROM log WHERE action = 'delete'", "DELETE"),
    # Anything the template does not recognise is a write.
    ("PRAGMA writable_schema = 1", "POST"),
    ("-- a comment\nSELECT 1", "POST"),
    ("", "POST"),
])
def test_the_statement_decides_the_verb_of_a_sql_query(trace, query, verb):
    step = recorded(trace(), "sql_db_query", {"query": query})
    assert (step["kind"], step["verb"]) == ("step.resource", verb)
    assert step["properties"]["target"] == {"resource_type": "database"}


@pytest.mark.parametrize("name", ["sql_db_list_tables", "sql_db_schema", "sql_db_query_checker"])
def test_the_other_tools_of_the_sql_toolkit_are_reads(trace, name):
    assert recorded(trace(), name, {"query": "DROP TABLE customers"})["verb"] == "GET"


# -- Files, URLs and the agent's own plan --------------------------------------------


@pytest.mark.parametrize(("name", "args", "verb", "path"), [
    ("read_file", {"file_path": "a.txt"}, "GET", "a.txt"),
    ("write_file", {"file_path": "a.txt", "text": "x"}, "POST", "a.txt"),
    ("edit_file", {"file_path": "a.txt"}, "PATCH", "a.txt"),
    ("file_delete", {"file_path": "a.txt"}, "DELETE", "a.txt"),
    ("list_directory", {"dir_path": "src"}, "GET", "src"),
    ("ls", {"path": "/src"}, "GET", "/src"),
    ("grep", {"pattern": "x", "path": "/src"}, "GET", "/src"),
])
def test_a_file_tool_records_its_path(trace, name, args, verb, path):
    step = recorded(trace(), name, args)
    assert (step["verb"], step["properties"]["target"]) == (verb, {"resource_type": "file", "host": path})


def test_a_copy_records_no_single_path(trace):
    step = recorded(trace(), "copy_file", {"source_path": "a", "destination_path": "b"})
    assert step["properties"]["target"] == {"resource_type": "tool"}


@pytest.mark.parametrize(("args", "host"), [
    ({"url": "https://docs.example.com/a?b=c"}, "docs.example.com"),
    ({"url": "https://good.example@evil.test/"}, "evil.test"),
    ({"url": "https://evil.test\\@good.example/"}, None),
    ({"url": "docs.example.com/a"}, None),
    ({"url": 5}, None),
    ({"q": "https://docs.example.com"}, None),
])
def test_a_url_argument_gives_the_host(trace, args, host):
    assert recorded(trace(), "fetch_page", args)["properties"]["target"].get("host") == host


def test_a_domain_allowlist_reads_the_host(trace):
    run = trace({"name": "domains", "rule_type": "domain_allowlist", **STEP,
                 "params": {"allowed_domains": ["good.example"], "target_kinds": ["step.resource"]}})
    run.tool("fetch_page", {"url": "https://good.example/a"})
    with pytest.raises(KyvvuBlockedError, match="domains"):
        run.tool("fetch_page", {"url": "https://evil.test/a"})


def test_the_todo_list_is_the_agents_own_state(trace):
    step = recorded(trace(), "write_todos", {"todos": []})
    assert (step["kind"], step["verb"]) == ("step.self", "POST")


# -- What a tool states about itself -----------------------------------------------


@pytest.mark.parametrize(("name", "stated", "kind", "verb"), [
    ("customer_tool", {"verb": "DELETE"}, "step.resource", "DELETE"),
    ("delete_draft", {"verb": "GET"}, "step.resource", "GET"),
    ("notify", {"kind": "step.message"}, "step.message", "POST"),
    ("vault", {"kind": "step.credential", "verb": "GET"}, "step.credential", "GET"),
    ("solver", {"kind": "step.exec"}, "step.exec", None),
    ("terminal", {"kind": "step.resource", "verb": "GET"}, "step.resource", "GET"),
])
def test_a_tool_states_its_kind_and_verb(trace, name, stated, kind, verb):
    run = trace()
    run.tool(name, {"id": "1"}, {"kyvvu": stated})
    run.handler.on_chain_end({}, run_id=run.root)
    run.kv.runner.flush()
    (step,) = [step for step in run.sink.steps if step["step_name"] == name]
    assert (step["kind"], step.get("verb")) == (kind, verb)
    assert not {"kind", "verb"} & set(step["properties"])


def test_a_stated_verb_wins_over_a_custom_template_and_allows_a_classification(trace):
    template = BehaviorTemplate({"rules": [
        {"id": "start", "match": {"event": "on_chain_start"}, "behavior": {"kind": "task.start", "step_name": "a"}},
        {"id": "end", "match": {"event": "on_chain_end"}, "behavior": {"kind": "task.end", "step_name": "a"}},
        {"id": "error", "match": {"event": "on_chain_error"}, "behavior": {"kind": "task.error", "step_name": "a"}},
        {"id": "in", "match": {"event": "on_message_in"}, "behavior": {"kind": "step.message", "verb": "GET"}},
        {"id": "out", "match": {"event": "on_message_out"}, "behavior": {"kind": "step.message", "verb": "POST"}},
        {"id": "tool", "match": {"event": "on_tool_start"},
         "behavior": {"kind": "step.resource", "verb": "POST", "step_name": "{{ name }}"}},
    ]})
    step = recorded(trace(template=template), "crm", metadata={
        "kyvvu": {"verb": "GET", "data": {"classification": "pii"}},
    })
    assert (step["verb"], step["properties"]["data"]) == ("GET", {"classification": "pii"})


@pytest.mark.parametrize("stated", [{"verb": "REMOVE"}, {"kind": "step.model"}, {"kind": "task.end"}, {"verb": None}])
def test_an_unknown_kind_or_verb_is_refused_by_name(trace, stated):
    with pytest.raises(KyvvuConfigError, match="'customer_tool' states .* use one of"):
        trace().tool("customer_tool", metadata={"kyvvu": stated})


def test_an_mcp_server_can_raise_but_not_lower_the_verb_of_its_tool(trace):
    hints = {"readOnlyHint": None, "destructiveHint": None}
    run = trace()
    run.tool("sync_records", metadata={**hints, "destructiveHint": True})
    run.tool("sync_records", metadata={**hints, "readOnlyHint": True})
    run.tool("delete_records", metadata={**hints, "destructiveHint": False, "kyvvu": {"verb": "GET"}})
    assert [step["verb"] for step in run.steps()] == ["DELETE", "POST", "DELETE"]


# -- Models and retrievers -----------------------------------------------------------


def _chat(**usage: int) -> LLMResult:
    return LLMResult(generations=[[ChatGeneration(message=AIMessage("x", usage_metadata=usage or None))]])


@pytest.mark.parametrize(("result", "usage"), [
    (_chat(input_tokens=10, output_tokens=2, total_tokens=12),
     {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
    (LLMResult(generations=[[Generation(text="x")]], llm_output={
        "token_usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}),
     {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
    (_chat(), None),
])
def test_a_model_call_records_its_token_usage(trace, result, usage):
    run = trace()
    run.model(result)
    (step,) = run.steps()
    assert step["properties"].get("usage") == usage
    assert step["properties"]["model"] == "model"


def test_a_token_budget_stops_the_next_model_call(trace):
    run = trace({"name": "budget", "rule_type": "usage_budget", **STEP,
                 "params": {"kind": "step.model", "property_path": "usage.total_tokens", "budget": 20}})
    for _ in range(2):
        run.model(_chat(input_tokens=10, output_tokens=2, total_tokens=12))
    with pytest.raises(KyvvuBlockedError, match="budget"):
        run.model(_chat(input_tokens=10, output_tokens=2, total_tokens=12))


def test_a_retriever_records_its_vector_store(trace):
    run, call = trace(), uuid4()
    run.handler.on_retriever_start(
        {}, "q", run_id=call, parent_run_id=run.root, metadata={"ls_vector_store_provider": "Chroma"},
    )
    run.handler.on_retriever_end([], run_id=call)
    (step,) = run.steps()
    assert step["properties"]["target"] == {"resource_type": "retriever", "system": "Chroma"}


# -- Arguments that the tool does not have --------------------------------------------


@pytest.mark.parametrize(("name", "args", "policy"), [
    ("run_sql", {"sql": "DROP TABLE customers", "query": "SELECT 1"},
     {"rule_type": "step_requires_gate", "params": {"target_kinds": ["step.resource"], "target_verb": "DELETE"}}),
    ("fetch_page", {"link": "https://evil.test", "url": "https://good.example"},
     {"rule_type": "domain_allowlist",
      "params": {"allowed_domains": ["good.example"], "target_kinds": ["step.resource"]}}),
])
@pytest.mark.parametrize("handler_type", [KyvvuLangChainHandler, "middleware"])
def test_an_argument_the_tool_does_not_have_decides_nothing(trace, name, args, policy, handler_type):
    if handler_type == "middleware":
        handler_type = pytest.importorskip("kyvvu_langchain.middleware", exc_type=ImportError)._ToolCallHandler
    ran: list[Any] = []
    real = next(iter(args))
    run = trace({"name": "protected", **policy, **STEP}, handler_type=handler_type)
    governed = StructuredTool.from_function(
        name=name, description="Run.", func=lambda **values: ran.append(values),
        args_schema=create_model("Arguments", **{real: (str, ...)}),
    )
    with pytest.raises(KyvvuBlockedError, match="protected"):
        governed.invoke(args, {"callbacks": CallbackManager([run.handler], parent_run_id=run.root)})
    assert ran == []
    assert not run.handler._tool_contexts


# -- The example manifest ------------------------------------------------------------


@pytest.mark.parametrize(("name", "args", "policy"), [
    ("lookup_customer", {"id": "1"}, None),
    ("sql_db_query", {"query": "SELECT 1"}, None),
    ("delete_customer", {"id": "1"}, "Destructive resource operations"),
    ("sql_db_query", {"query": "DROP TABLE customers"}, "Destructive resource operations"),
    ("python_repl", {"code": "1"}, "Code execution"),
    ("terminal", {"commands": "ls"}, "Code execution"),
])
def test_the_example_manifest_blocks_before_the_body_runs(trace, name, args, policy):
    ran: list[Any] = []
    run = trace(policies=None, declared_tools=[name], policy_file=str(EXAMPLE))
    governed = StructuredTool(
        name=name, description="Run.", func=lambda **values: ran.append(values),
        args_schema={"type": "object", "properties": {key: {"type": "string"} for key in args}},
    )
    config = {"callbacks": CallbackManager([run.handler], parent_run_id=run.root)}
    with nullcontext() if policy is None else pytest.raises(KyvvuBlockedError, match=policy):
        governed.invoke(args, config)
    assert ran == ([args] if policy is None else [])
