"""Test custom template with a named rule for a specific tool."""
from __future__ import annotations

from unittest.mock import MagicMock
from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_custom_template_with_named_tool_rule(tmp_path):
    """Custom template produces rich Behavior properties for a specific tool."""
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_templates import BehaviorTemplate

    yaml_file = tmp_path / "custom_lc.yaml"
    yaml_file.write_text("""
name: custom-langchain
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

  - id: special_search
    match:
      event: "on_tool_start"
      name: "search_web"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "search_web"
      properties:
        tool:
          category: "web_search"
          compliance_note: "external_data_access"
""")
    custom = BehaviorTemplate.from_path(yaml_file)
    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    h = KyvvuLangChainHandler(kv, template=custom)

    root = run_id()
    h.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    tool_run = run_id()
    h.on_tool_start(
        serialized={"name": "search_web"}, input_str="query",
        run_id=tool_run, parent_run_id=root,
    )
    intended = mock_runner.evaluate.call_args[0][0]
    assert intended.properties["tool"]["category"] == "web_search"
    assert intended.properties["tool"]["compliance_note"] == "external_data_access"
