"""Custom LangChain events retain governance metadata and framework tags."""
from __future__ import annotations

import time
from unittest.mock import patch
from uuid import uuid4

import pytest

from kyvvu.exceptions import KyvvuBlockedError


@pytest.fixture
def handler(tmp_path):
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler
    from kyvvu_engine import KyvvuRunner
    from kyvvu_templates import BehaviorTemplate

    template_path = tmp_path / "governed_events.yaml"
    template_path.write_text("""
name: governed-events
version: "1.0"
rules:
  - id: chain_start
    match: {event: on_chain_start}
    behavior: {kind: task.start}
  - id: chain_end
    match: {event: on_chain_end}
    behavior: {kind: task.end}
  - id: agent_finish
    match: {event: on_agent_finish}
    behavior: {kind: task.end}
  - id: chain_error
    match: {event: on_chain_error}
    behavior: {kind: task.error}
  - id: tool
    match: {event: on_tool_start}
    behavior: {kind: step.resource, verb: GET}
  - id: custom
    match: {event: on_custom_event}
    behavior: {kind: step.resource, verb: GET}
""")
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="agent",
        agent_id="agent-001", read_only_tools=["fetch"],
    )
    runner = KyvvuRunner(kv._settings)
    runner._engine.load_policies([{
        "id": 1,
        "name": "Deny confidential resources",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {"condition": {"rule_type": "field_in_list", "params": {
            "field": "properties.data.class", "values": ["confidential"],
        }}},
        "severity": "critical",
        "enabled": True,
        "agent_id": None,
        "risk_classification": None,
    }])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    return KyvvuLangChainHandler(kv, template=BehaviorTemplate.from_path(template_path))


@pytest.mark.parametrize("callback", ["tool", "custom"])
def test_metadata_classification_blocks_governed_resource_for_each_callback(handler, callback):
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    public_metadata = {"kyvvu": {"data": {"class": "public"}}}
    if callback == "tool":
        handler.on_tool_start(
            serialized={"name": "fetch"}, input_str="x", run_id=uuid4(), parent_run_id=root,
            metadata=public_metadata,
        )
    else:
        handler.on_custom_event(name="fetch", data={}, run_id=uuid4(), parent_run_id=root, metadata=public_metadata)

    metadata = {"kyvvu": {"data": {"class": "confidential"}}}
    with pytest.raises(KyvvuBlockedError):
        if callback == "tool":
            handler.on_tool_start(
                serialized={"name": "fetch"}, input_str="x", run_id=uuid4(), parent_run_id=root,
                metadata=metadata,
            )
        else:
            handler.on_custom_event(name="fetch", data={}, run_id=uuid4(), parent_run_id=root, metadata=metadata)


def test_custom_event_forwards_tags_into_step_properties(handler):
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with patch.object(handler.kv.runner, "evaluate", wraps=handler.kv.runner.evaluate) as evaluate:
        handler.on_custom_event(
            name="fetch", data={}, run_id=uuid4(), parent_run_id=root,
            tags=["sensitive", "seq:internal"],
        )
    assert evaluate.call_args.args[0].properties["tags"] == ["sensitive"]


def test_custom_event_keeps_tags_alongside_metadata_properties(handler):
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with patch.object(handler.kv.runner, "evaluate", wraps=handler.kv.runner.evaluate) as evaluate:
        handler.on_custom_event(
            name="fetch", data={}, run_id=uuid4(), parent_run_id=root,
            metadata={"kyvvu": {"data": {"class": "public"}}},
            tags=["reviewed", "seq:internal"],
        )
    properties = evaluate.call_args.args[0].properties
    assert properties["data"]["class"] == "public"
    assert properties["tags"] == ["reviewed"]


def test_custom_event_excludes_metadata_outside_kyvvu_overlay(handler):
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    with patch.object(handler.kv.runner, "evaluate", wraps=handler.kv.runner.evaluate) as evaluate:
        handler.on_custom_event(
            name="fetch", data={}, run_id=uuid4(), parent_run_id=root,
            metadata={"kyvvu": {"data": {"class": "public"}}, "secret_note": "private"},
        )
    properties = evaluate.call_args.args[0].properties
    assert properties["data"]["class"] == "public"
    assert "secret_note" not in properties
    assert "metadata" not in properties
