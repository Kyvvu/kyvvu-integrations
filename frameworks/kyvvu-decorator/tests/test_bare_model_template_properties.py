"""Bundled model templates emit the AAG model identity as a string."""

from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate


@pytest.mark.parametrize(
    ("template_name", "context"),
    [
        (
            "decorator",
            {"kind": "step.model", "name": "complete", "kwargs": {
                "model": "gpt-4o", "provider": "openai", "temperature": 0.7,
            }},
        ),
        (
            "langchain",
            {"event": "on_llm_start", "name": "gpt-4o", "serialized": {"name": "ChatOpenAI"}},
        ),
        (
            "langchain",
            {"event": "on_chat_model_start", "name": "gpt-4o", "serialized": {"name": "ChatOpenAI"}},
        ),
        (
            "langgraph",
            {"event": "on_llm_start", "name": "gpt-4o", "serialized": {"name": "ChatOpenAI"}},
        ),
        (
            "langgraph",
            {"event": "on_chat_model_start", "name": "gpt-4o", "serialized": {"name": "ChatOpenAI"}},
        ),
    ],
)
def test_builtin_model_steps_use_string_identity(
    template_name: str, context: dict[str, object],
) -> None:
    matched = load(template_name).match(context)
    assert matched is not None
    assert matched["kind"] == "step.model"
    props = matched["properties"]
    assert props["model"] == "gpt-4o"
    if template_name == "decorator":
        assert props["provider"] == "openai"
        assert str(props["model_params"]["temperature"]) == "0.7"
    else:
        assert "provider" not in props


@pytest.mark.parametrize(
    ("pattern", "event"),
    [("rag", "generate"), ("react", "thought"), ("human-in-the-loop", "propose")],
)
def test_pattern_model_steps_use_string_identity(pattern: str, event: str) -> None:
    path = (
        Path(__file__).resolve().parents[3]
        / "frameworks/kyvvu-decorator/docs/templates" / f"{pattern}.pattern.yaml"
    )
    matched = BehaviorTemplate.from_path(path).match({"event": event, "model_name": "gpt-4o"})
    assert matched is not None
    assert matched["kind"] == "step.model"
    assert matched["properties"]["model"] == "gpt-4o"


