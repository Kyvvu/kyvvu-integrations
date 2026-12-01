"""Behavioral match tests for agent pattern templates.

Verifies that each pattern template's rules produce the correct output
when matched against realistic contexts.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu_templates import BehaviorTemplate

PATTERNS_DIR = Path(__file__).resolve().parents[4] / "frameworks/kyvvu-decorator/docs/templates"


# ===========================================================================
# RAG pattern
# ===========================================================================


class TestRagPattern:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return BehaviorTemplate.from_path(PATTERNS_DIR / "rag.pattern.yaml")

    def test_retriever_call(self, template: BehaviorTemplate) -> None:
        result = template.match(
            {
                "event": "retrieve",
                "tool_name": "vector_search",
                "retriever_url": "https://pinecone.io",
            }
        )
        assert result is not None
        assert result["kind"] == "step.resource"
        assert result["verb"] == "GET"
        assert result["step_name"] == "vector_search"
        assert result["properties"]["target"]["host"] == "https://pinecone.io"

    def test_model_call(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "generate", "model_name": "gpt-4o"})
        assert result is not None
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["properties"]["model"] == "gpt-4o"

    def test_response_delivery(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "respond", "channel": "slack"})
        assert result is not None
        assert result["kind"] == "step.message"
        assert result["verb"] == "POST"
        assert result["properties"]["message"]["channel"] == "slack"

    def test_fallback(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "unknown_event"})
        assert result is not None
        assert result["kind"] == "step.unknown"


# ===========================================================================
# ReAct pattern
# ===========================================================================


class TestReactPattern:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return BehaviorTemplate.from_path(PATTERNS_DIR / "react.pattern.yaml")

    def test_thought(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "thought", "model_name": "claude-4"})
        assert result is not None
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["properties"]["model"] == "claude-4"

    def test_action(self, template: BehaviorTemplate) -> None:
        result = template.match(
            {
                "event": "action",
                "tool_name": "web_search",
                "verb": "GET",
            }
        )
        assert result is not None
        assert result["kind"] == "step.resource"
        assert result["verb"] == "GET"
        assert result["step_name"] == "web_search"

    def test_observation(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "observation", "tool_name": "web_search"})
        assert result is not None
        assert result["kind"] == "step.resource"
        assert result["verb"] == "GET"
        assert result["step_name"] == "web_search"

    def test_fallback(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "something_else"})
        assert result is not None
        assert result["kind"] == "step.unknown"


# ===========================================================================
# Human-in-the-loop pattern
# ===========================================================================


class TestHumanInTheLoopPattern:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return BehaviorTemplate.from_path(PATTERNS_DIR / "human-in-the-loop.pattern.yaml")

    def test_propose(self, template: BehaviorTemplate) -> None:
        result = template.match(
            {
                "event": "propose",
                "action_name": "send_email",
                "model_name": "gpt-4o",
            }
        )
        assert result is not None
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["step_name"] == "send_email"

    def test_approve(self, template: BehaviorTemplate) -> None:
        result = template.match(
            {
                "event": "approve",
                "approver": "admin",
                "decision": "pass",
            }
        )
        assert result is not None
        assert result["kind"] == "step.gate"
        assert result["properties"]["kind"] == "human"
        assert "guard" not in result["properties"]
        assert result["output"]["decision"] == "pass"

    def test_execute(self, template: BehaviorTemplate) -> None:
        result = template.match(
            {
                "event": "execute",
                "action_name": "send_email",
                "target_url": "https://smtp.example.com",
            }
        )
        assert result is not None
        assert result["kind"] == "step.resource"
        assert result["verb"] == "POST"
        assert result["properties"]["target"]["host"] == "https://smtp.example.com"

    def test_fallback(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "cancel"})
        assert result is not None
        assert result["kind"] == "step.unknown"


# ===========================================================================
# Multi-agent pattern
# ===========================================================================


class TestMultiAgentPattern:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return BehaviorTemplate.from_path(PATTERNS_DIR / "multi-agent.pattern.yaml")

    def test_delegation(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "delegate", "child_agent": "research-bot"})
        assert result is not None
        assert result["kind"] == "step.self"
        assert result["verb"] == "POST"
        assert result["step_name"] == "research-bot"

    def test_child_response(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "child_result", "child_agent": "research-bot"})
        assert result is not None
        assert result["kind"] == "step.self"
        assert result["verb"] == "GET"
        assert result["step_name"] == "research-bot"

    def test_fallback(self, template: BehaviorTemplate) -> None:
        result = template.match({"event": "timeout"})
        assert result is not None
        assert result["kind"] == "step.unknown"
