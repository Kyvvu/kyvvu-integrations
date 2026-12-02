"""Tool ``metadata['kyvvu']`` + ``tags`` forwarding into step properties (#285).

These are unit/property tests using the mock-runner ``handler`` fixture. Each
test opens a task via ``on_chain_start`` first, resets the mock, then drives the
target callback and asserts on the Behavior handed to ``runner.evaluate`` — i.e.
``handler.kv.runner.evaluate.call_args[0][0].properties``.

They exercise the Phase 1 ``_build_properties`` / ``_warn_property_conflicts``
logic directly and would fail if that logic were wrong (e.g. no forwarding,
wrong precedence, missing dedupe, or arbitrary metadata leaking through).
"""
from __future__ import annotations

from unittest.mock import MagicMock

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def _reset(handler) -> None:  # type: ignore[no-untyped-def]
    """Reset the mock runner to a clean allow after the task-start noise."""
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)


def _props(handler):  # type: ignore[no-untyped-def]
    """Return the properties of the last Behavior passed to runner.evaluate."""
    return handler.kv.runner.evaluate.call_args[0][0].properties


def _open_task(handler):  # type: ignore[no-untyped-def]
    """Open a top-level task and return its run_id, mock reset."""
    root = run_id()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)
    _reset(handler)
    return root


def test_tool_metadata_reaches_properties(handler) -> None:  # type: ignore[no-untyped-def]
    """A tool's metadata['kyvvu'] is forwarded, and template props survive."""
    root = _open_task(handler)
    tool = run_id()
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=tool, parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "financial"}}},
    )
    props = _props(handler)
    assert props["data"]["classification"] == "financial"
    # The built-in tool_default rule sets target.resource_type == "tool" — it must
    # still be present alongside the forwarded metadata (sibling merge).
    assert props["target"]["resource_type"] == "tool"


def test_tool_metadata_overrides_template_leaf_and_keeps_siblings(tmp_path, caplog) -> None:  # type: ignore[no-untyped-def]
    """A tool's declared leaf wins while sibling template properties remain."""
    import logging
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_templates import BehaviorTemplate

    yaml_file = tmp_path / "override_lc.yaml"
    yaml_file.write_text("""
name: override-langchain
version: "1.0"
rules:
  - id: chain_start
    match:
      event: "on_chain_start"
    behavior:
      kind: "task.start"
      step_name: "{{ name | default('chain') }}"

  - id: chain_end
    match:
      event: "on_chain_end"
    behavior:
      kind: "task.end"

  - id: agent_finish
    match:
      event: "on_agent_finish"
    behavior:
      kind: "task.end"

  - id: chain_error
    match:
      event: "on_chain_error"
    behavior:
      kind: "task.error"

  - id: invoice_tool
    match:
      event: "on_tool_start"
      name: "get_invoice"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "get_invoice"
      properties:
        data:
          classification: "public"
          region: "eu"
""")
    custom = BehaviorTemplate.from_path(yaml_file)
    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-1",
               read_only_tools=["get_invoice"])  # type: ignore[call-arg]
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    h = KyvvuLangChainHandler(kv, template=custom)

    root = run_id()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    tool = run_id()
    with caplog.at_level(logging.WARNING, logger="kyvvu_langchain.langchain"):
        h.on_tool_start(
            serialized={"name": "get_invoice"}, input_str="q",
            run_id=tool, parent_run_id=root,
            metadata={"kyvvu": {"data": {
                "classification": "financial", "owner": "finance",
            }}},
        )
    props = mock_runner.evaluate.call_args[0][0].properties
    assert props["data"] == {
        "classification": "financial", "region": "eu", "owner": "finance",
    }
    assert any(
        "data.classification" in record.getMessage()
        and "applied" in record.getMessage()
        for record in caplog.records
    )


def test_btmpl_and_metadata_sibling_merge(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Template key (target.*) and metadata key (data.*) both survive the merge."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_templates import BehaviorTemplate

    yaml_file = tmp_path / "sibling_lc.yaml"
    yaml_file.write_text("""
name: sibling-langchain
version: "1.0"
rules:
  - id: chain_start
    match:
      event: "on_chain_start"
    behavior:
      kind: "task.start"
      step_name: "{{ name | default('chain') }}"

  - id: chain_end
    match:
      event: "on_chain_end"
    behavior:
      kind: "task.end"

  - id: agent_finish
    match:
      event: "on_agent_finish"
    behavior:
      kind: "task.end"

  - id: chain_error
    match:
      event: "on_chain_error"
    behavior:
      kind: "task.error"

  - id: invoice_tool
    match:
      event: "on_tool_start"
      name: "get_invoice"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "get_invoice"
      properties:
        target:
          resource_type: "financial_system"
""")
    custom = BehaviorTemplate.from_path(yaml_file)
    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-1",
               read_only_tools=["get_invoice"])  # type: ignore[call-arg]
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    h = KyvvuLangChainHandler(kv, template=custom)

    root = run_id()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    tool = run_id()
    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=tool, parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "financial"}}},
    )
    props = mock_runner.evaluate.call_args[0][0].properties
    # Metadata adds a NEW top-level key (data) — the template's target key must
    # not be clobbered by the deep-merge.
    assert props["target"]["resource_type"] == "financial_system"
    assert props["data"]["classification"] == "financial"


def test_conflict_warning_emitted_once(handler, caplog) -> None:  # type: ignore[no-untyped-def]
    """A genuine leaf override warns exactly once even across two tool calls."""
    import logging

    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_templates import BehaviorTemplate
    from .conftest import run_id as _rid

    # Template gives the tool a conflicting leaf so the overlay genuinely differs.
    yaml = """
name: conflict-langchain
version: "1.0"
rules:
  - id: chain_start
    match:
      event: "on_chain_start"
    behavior:
      kind: "task.start"
      step_name: "{{ name | default('chain') }}"

  - id: chain_end
    match:
      event: "on_chain_end"
    behavior:
      kind: "task.end"

  - id: agent_finish
    match:
      event: "on_agent_finish"
    behavior:
      kind: "task.end"

  - id: chain_error
    match:
      event: "on_chain_error"
    behavior:
      kind: "task.error"
  - id: invoice_tool
    match:
      event: "on_tool_start"
      name: "get_invoice"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "get_invoice"
      properties:
        data:
          classification: "public"
"""
    import tempfile
    import os

    fd, path = tempfile.mkstemp(suffix=".yaml")
    os.write(fd, yaml.encode())
    os.close(fd)
    custom = BehaviorTemplate.from_path(path)

    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-1",
               read_only_tools=["get_invoice"])  # type: ignore[call-arg]
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    h = KyvvuLangChainHandler(kv, template=custom)

    root = _rid()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    meta = {"kyvvu": {"data": {"classification": "financial"}}}
    with caplog.at_level(logging.WARNING, logger="kyvvu_langchain.langchain"):
        # Same tool called twice — dedupe must keep it to a single warning.
        for _ in range(2):
            h.on_tool_start(
                serialized={"name": "get_invoice"}, input_str="q",
                run_id=_rid(), parent_run_id=root, metadata=meta,
            )

    conflict_records = [
        r for r in caplog.records
        if "overrides template property" in r.getMessage()
    ]
    assert len(conflict_records) == 1, [r.getMessage() for r in conflict_records]
    msg = conflict_records[0].getMessage()
    assert "get_invoice" in msg
    assert "data.classification" in msg
    os.unlink(path)


def test_no_warning_when_metadata_adds_new_key(handler, caplog) -> None:  # type: ignore[no-untyped-def]
    """Metadata adding a key absent from the template is not a conflict."""
    import logging

    root = _open_task(handler)
    with caplog.at_level(logging.WARNING, logger="kyvvu_langchain.langchain"):
        handler.on_tool_start(
            serialized={"name": "get_invoice"}, input_str="q",
            run_id=run_id(), parent_run_id=root,
            # Built-in tool_default template only sets target.resource_type;
            # data.classification is a brand-new key → no override → no warning.
            metadata={"kyvvu": {"data": {"classification": "financial"}}},
        )
    conflict_records = [
        r for r in caplog.records
        if "overrides template property" in r.getMessage()
    ]
    assert conflict_records == []


def test_tags_forwarded_and_internal_filtered(handler) -> None:  # type: ignore[no-untyped-def]
    """Framework tags are forwarded; internal seq:/graph:/langsmith: are dropped."""
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        tags=["finance", "seq:step:1", "graph:x", "langsmith:hidden"],
    )
    props = _props(handler)
    assert props["tags"] == ["finance"]


def test_no_metadata_no_tags_regression(handler) -> None:  # type: ignore[no-untyped-def]
    """No metadata + no tags → properties are exactly the template baseline."""
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
    )
    props = _props(handler)
    # Built-in tool_default rule → target.resource_type only. No tags/data keys.
    assert props == {
        "target": {"resource_type": "tool"},
        "call_id": str(handler.kv.runner.evaluate.call_args[0][0].action_id),
    }


def test_non_kyvvu_metadata_ignored(handler) -> None:  # type: ignore[no-untyped-def]
    """Arbitrary LangChain metadata (no 'kyvvu' key) must NOT become properties.

    This is the critical guard: only ``metadata['kyvvu']`` is a self-declaration.
    A ``langgraph_node`` or an ``other`` key must never leak into properties via
    the LangChain base handler.
    """
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        metadata={"langgraph_node": "x", "other": 1},
    )
    props = _props(handler)
    assert props == {
        "target": {"resource_type": "tool"},
        "call_id": str(handler.kv.runner.evaluate.call_args[0][0].action_id),
    }


def test_metadata_on_retriever(handler) -> None:  # type: ignore[no-untyped-def]
    """Retriever metadata['kyvvu'] is forwarded too."""
    root = _open_task(handler)
    handler.on_retriever_start(
        serialized={"name": "vectorstore"}, query="q",
        run_id=run_id(), parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "pii"}}},
    )
    props = _props(handler)
    assert props["data"]["classification"] == "pii"
    # Retriever template sets its own resource_type.
    assert props["target"]["resource_type"] == "retriever"


def test_metadata_on_model(handler) -> None:  # type: ignore[no-untyped-def]
    """LLM (step.model) metadata['kyvvu'] is forwarded too."""
    root = _open_task(handler)
    handler.on_llm_start(
        serialized={"name": "gpt-4o"}, prompts=["hi"],
        run_id=run_id(), parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "financial"}}},
    )
    props = _props(handler)
    assert props["data"]["classification"] == "financial"
    # Template model identity still present.
    assert props["model"] == "gpt-4o"
