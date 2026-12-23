"""A tool's verb comes from the client's declarations, the template, or its name."""
from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError, KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine import KyvvuRunner
from kyvvu_engine.schemas import Action, EvalResult
from kyvvu_templates import BehaviorTemplate


def _handler(**options: object) -> KyvvuLangChainHandler:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="tools",
        agent_id="agent-tools", **options,  # type: ignore[arg-type]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return KyvvuLangChainHandler(kv)


def _tool_verb(handler: KyvvuLangChainHandler, name: str, **kwargs: object) -> str:
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    tool_run = uuid4()
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    handler.on_tool_start(
        serialized={"name": name}, input_str="input", run_id=tool_run,
        parent_run_id=root, **kwargs,
    )
    evaluated = handler.kv.runner.evaluate.call_args.args[0]
    handler.on_tool_end(output="done", run_id=tool_run, parent_run_id=root)
    recorded = [
        call.args[0] for call in handler.kv.runner.record.call_args_list
        if call.args[0].step_name == name
    ]
    assert len(recorded) == 1
    assert evaluated.kind.value == recorded[0].kind.value == "step.resource"
    assert evaluated.step_name == recorded[0].step_name == name
    assert evaluated.verb == recorded[0].verb
    assert recorded[0].verb is not None
    return recorded[0].verb.value


@pytest.mark.parametrize(("name", "verb"), [
    ("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST"),
])
def test_undeclared_tool_records_the_verb_of_its_name(name: str, verb: str) -> None:
    assert _tool_verb(_handler(), name) == verb


def test_read_only_tool_uses_exact_name_and_overrides_the_template() -> None:
    assert _tool_verb(_handler(read_only_tools=["query_kb"]), "query_kb") == "GET"
    assert _tool_verb(_handler(read_only_tools=["query_kb"]), "query_kb2") == "POST"
    assert _tool_verb(_handler(read_only_tools=["write_report"]), "write_report") == "GET"


def test_declared_write_tool_overrides_read_name_template() -> None:
    assert _tool_verb(_handler(write_tools=["search_kb"]), "search_kb") == "POST"


def _custom_template(tmp_path: Path, verb: str) -> BehaviorTemplate:
    path = tmp_path / "tools.yaml"
    path.write_text(f"""
name: tool-template
version: "1"
rules:
  - id: start
    match: {{event: on_chain_start}}
    behavior: {{kind: task.start, step_name: agent}}
  - id: end
    match: {{event: on_chain_end}}
    behavior: {{kind: task.end, step_name: agent}}
  - id: error
    match: {{event: on_chain_error}}
    behavior: {{kind: task.error, step_name: agent}}
  - id: tool
    match: {{event: on_tool_start}}
    behavior: {{kind: step.resource, verb: {verb}, step_name: "{{{{ name }}}}"}}
""")
    return BehaviorTemplate.from_path(path)


@pytest.mark.parametrize("verb", ["GET", "PATCH", "DELETE"])
def test_custom_template_verb_is_recorded(tmp_path: Path, verb: str) -> None:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="tools",
        agent_id="agent-tools",
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    handler = KyvvuLangChainHandler(kv, template=_custom_template(tmp_path, verb))
    assert _tool_verb(handler, "customer_tool") == verb


def test_write_declaration_overrides_a_custom_template_get(tmp_path: Path) -> None:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="tools",
        agent_id="agent-tools", write_tools=["search_kb"],  # type: ignore[call-arg]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    handler = KyvvuLangChainHandler(kv, template=_custom_template(tmp_path, "GET"))
    assert _tool_verb(handler, "search_kb") == "POST"


def test_read_only_tool_declarations_do_not_come_from_environment(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KV_READ_ONLY_TOOLS", "query_kb")
    assert _tool_verb(_handler(), "query_kb") == "POST"


def test_write_tool_declarations_do_not_come_from_environment(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KV_WRITE_TOOLS", "search_kb")
    handler = _handler()
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with pytest.raises(KyvvuConfigError, match="search_kb"):
        handler.on_tool_start(
            serialized={"name": "search_kb"}, input_str="query", run_id=uuid4(),
            parent_run_id=root,
            metadata={"kyvvu": {"data": {"classification": "pii"}}},
        )


@pytest.mark.parametrize(
    "properties",
    [
        {"data": {"classification": "pii"}},
        {"target": {"trust": "untrusted"}},
    ],
)
def test_sensitive_tool_requires_an_explicit_verb_declaration(
    properties: dict[str, object],
) -> None:
    handler = _handler()
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with pytest.raises(KyvvuConfigError, match="search_kb"):
        handler.on_tool_start(
            serialized={"name": "search_kb"}, input_str="query", run_id=uuid4(),
            parent_run_id=root, metadata={"kyvvu": properties},
        )


def test_explicit_write_declaration_allows_sensitive_properties() -> None:
    assert _tool_verb(
        _handler(write_tools=["search_kb"]), "search_kb",
        metadata={"kyvvu": {"data": {"classification": "pii"}}},
    ) == "POST"


def test_undeclared_tool_without_an_approval_gate_is_blocked() -> None:
    policy = {
        "id": 1, "name": "Approve writes", "enforcement_point": "step_execution",
        "rule_type": "step_requires_gate",
        "params": {"target_kinds": ["step.resource"], "target_verb": "POST", "gate_kind": "human"},
        "severity": "critical", "enabled": True,
    }
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="tools",
        agent_id="agent-tools",
    )
    runner = KyvvuRunner(kv._settings)
    runner._engine.load_policies([policy])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    handler = KyvvuLangChainHandler(kv)
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start(
            serialized={"name": "query_kb"}, input_str="query",
            run_id=uuid4(), parent_run_id=root,
        )


def test_declared_pii_read_still_taints_a_later_write() -> None:
    policy = {
        "id": 1, "name": "Keep PII inside", "enforcement_point": "step_execution",
        "rule_type": "tainted_path_block",
        "params": {
            "taint_kind": "step.resource", "taint_verb": "GET",
            "taint_property_filter": {"data.classification": "pii"},
            "target_kinds": ["step.resource"], "target_verb": "POST",
        },
        "severity": "critical", "enabled": True,
    }
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="tools",
        agent_id="agent-tools", read_only_tools=["get_customer"],
        write_tools=["send_email"],  # type: ignore[call-arg]
    )
    runner = KyvvuRunner(kv._settings)
    runner._engine.load_policies([policy])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    handler = KyvvuLangChainHandler(kv)
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    read = uuid4()
    handler.on_tool_start(
        serialized={"name": "get_customer"}, input_str="42", run_id=read,
        parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "pii"}}},
    )
    with patch.object(runner, "record", wraps=runner.record) as recorded:
        handler.on_tool_end(output="customer", run_id=read, parent_run_id=root)
    read_steps = [
        call.args[0] for call in recorded.call_args_list
        if call.args[0].step_name == "get_customer"
    ]
    assert len(read_steps) == 1
    assert read_steps[0].verb.value == "GET"
    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start(
            serialized={"name": "send_email"}, input_str="customer",
            run_id=uuid4(), parent_run_id=root,
        )
