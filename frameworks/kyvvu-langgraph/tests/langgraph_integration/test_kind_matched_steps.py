# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""LangGraph callbacks use a template-derived kind and export the resolved behavior."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from langchain_core.outputs import Generation, LLMResult

from kyvvu import Kyvvu
from kyvvu_langgraph import KyvvuLangGraphHandler
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter
from kyvvu_templates import BehaviorTemplate


def test_langgraph_model_callback_matches_kind_and_exports_resolved_step() -> None:
    template = BehaviorTemplate({
        "name": "langgraph-kind-context",
        "format_version": 2,
        "context_keys": ["event", "kind"],
        "context": {"kind": {"$expr": "'step.model' if raw.get('event') == 'on_llm_start' else raw.get('kind')"}},
        "rules": [
            {
                "id": event,
                "match": {"event": event},
                "behavior": {
                    "kind": action_kind,
                    "step_name": event,
                    **({"verb": "GET" if event == "on_message_in" else "POST"}
                       if action_kind == "step.message" else {}),
                },
            }
            for event, action_kind in (
                ("on_chain_start", "task.start"),
                ("on_chain_end", "task.end"),
                ("on_chain_error", "task.error"),
                ("on_message_in", "step.message"),
                ("on_message_out", "step.message"),
            )
        ] + [{
            "id": "model-by-kind",
            "match": {"event": "on_llm_start", "kind": "step.model"},
            "behavior": {"kind": "step.exec", "step_name": "matched-model-kind"},
        }],
    })
    client = Kyvvu(
        agent_id="langgraph-kind-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    captured: list[dict[str, Any]] = []
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )
    handler = KyvvuLangGraphHandler(client, template=template)
    root_id, model_id = uuid4(), uuid4()

    handler.on_chain_start({"name": "Graph"}, {"input": "hello"}, run_id=root_id)
    handler.on_llm_start(
        {"name": "ChatOpenAI"}, ["hello"], run_id=model_id,
        parent_run_id=root_id, metadata={"langgraph_node": "writer"},
    )
    handler.on_llm_end(
        LLMResult(generations=[[Generation(text="reply")]]),
        run_id=model_id, parent_run_id=root_id,
    )
    handler.on_chain_end({"output": "reply"}, run_id=root_id)

    [step] = [step for step in captured if step["step_name"] == "matched-model-kind"]
    assert step["kind"] == "step.exec"
    assert "step_type" not in step
