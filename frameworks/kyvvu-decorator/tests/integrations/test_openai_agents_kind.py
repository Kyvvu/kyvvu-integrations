# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The OpenAI Agents example exports steps selected by kind rules."""

from __future__ import annotations

import asyncio
import runpy
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

import kyvvu
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_engine.io.exporters.callback import CallbackExporter
from kyvvu_templates import BehaviorTemplate


def test_openai_agents_model_step_matches_kind_and_exports_resolved_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    template = BehaviorTemplate({
        "name": "openai-agents-kind-context",
        "rules": [
            {
                "id": action_kind,
                "match": {"kind": action_kind},
                "behavior": {"kind": action_kind, "step_name": action_kind},
            }
            for action_kind in ("task.start", "task.end", "task.error", "task.idle")
        ] + [{
            "id": "model-by-kind",
            "match": {"kind": "step.model"},
            "behavior": {"kind": "step.resource", "verb": "POST", "step_name": "matched-model-kind"},
        }],
    })
    client = Kyvvu(
        agent_id="openai-agents-kind-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
        template=template,
    )
    captured: list[dict[str, Any]] = []
    client.runner._exporters.append(
        CallbackExporter(lambda _agent, _task, steps: captured.extend(steps))
    )

    agents = ModuleType("agents")

    async def run_agent(_agent: Any, _query: str) -> SimpleNamespace:
        return SimpleNamespace(final_output="reply")

    agents.Agent = SimpleNamespace  # type: ignore[attr-defined]
    agents.Runner = SimpleNamespace(run=run_agent)  # type: ignore[attr-defined]
    agents.function_tool = lambda fn: fn  # type: ignore[attr-defined]
    dotenv = ModuleType("dotenv")
    dotenv.load_dotenv = lambda _path: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "agents", agents)
    monkeypatch.setitem(sys.modules, "dotenv", dotenv)
    monkeypatch.setattr(kyvvu, "Kyvvu", lambda **_options: client)
    monkeypatch.setattr(client, "register_agent", lambda **_options: None)
    monkeypatch.setenv("KV_API_KEY", "KvKey-test")

    example = Path(__file__).resolve().parents[4] / "utilities/zoo" / "openai-agents" / "agent_kyvvu.py"
    namespace = runpy.run_path(str(example))
    client.start_task("openai-agents-kind-task")
    assert asyncio.run(namespace["run_agent"]("hello")) == "reply"
    client.end_task()

    [step] = [step for step in captured if step["step_name"] == "matched-model-kind"]
    assert step["kind"] == "step.resource"
    assert "step_type" not in step
