"""Every built-in template rule names an event its handler actually emits.

A rule for an event the handler never puts in a template context is dead: it
reads as behavior the integration has and never fires. The LangGraph template
once mapped ``on_agent_finish`` to ``task.end`` while
``KyvvuLangChainHandler.on_agent_finish`` is deliberately a no-op.

``emitted_events`` on each handler is the single source: every context the
handler builds goes through ``_event``, which refuses an event outside it, so
the set cannot quietly fall behind the code that emits.
"""
from __future__ import annotations

from importlib.resources import files
from typing import Any

import pytest
import yaml

from kyvvu.templates import load
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_langgraph import KyvvuLangGraphHandler

_HANDLERS: list[tuple[str, type[KyvvuLangChainHandler]]] = [
    ("langgraph", KyvvuLangGraphHandler),
]


def _rule_events(template_name: str) -> list[tuple[str, Any]]:
    rules = load(template_name)._data["rules"]
    return [
        (rule["id"], rule["match"]["event"])
        for rule in rules
        if "event" in rule.get("match", {})
    ]


@pytest.mark.parametrize(("template_name", "handler_cls"), _HANDLERS)
def test_handler_uses_the_template_under_test(
    template_name: str, handler_cls: type[KyvvuLangChainHandler],
) -> None:
    assert handler_cls.template_name == template_name


@pytest.mark.parametrize(("template_name", "handler_cls"), _HANDLERS)
def test_every_rule_event_is_emitted_by_the_handler(
    template_name: str, handler_cls: type[KyvvuLangChainHandler],
) -> None:
    events = _rule_events(template_name)
    assert events, f"{template_name} template has no event rules"
    dead = [
        (rule_id, event) for rule_id, event in events
        if not isinstance(event, str) or event not in handler_cls.emitted_events
    ]
    assert not dead, (
        f"{template_name} template rules match events {handler_cls.__name__} "
        f"never emits: {dead}"
    )


@pytest.mark.parametrize(("template_name", "handler_cls"), _HANDLERS)
def test_every_boundary_event_is_declared(
    template_name: str, handler_cls: type[KyvvuLangChainHandler],
) -> None:
    for contexts in handler_cls.boundary_contexts.values():
        for context in contexts:
            assert context["event"] in handler_cls.emitted_events


def test_agent_finish_is_not_an_emitted_event() -> None:
    assert "on_agent_finish" not in KyvvuLangGraphHandler.emitted_events
    with pytest.raises(ValueError, match="on_agent_finish"):
        KyvvuLangGraphHandler._event("on_agent_finish")


def test_interrupt_is_emitted_by_langgraph_only() -> None:
    assert "on_interrupt" in KyvvuLangGraphHandler.emitted_events
    assert "on_interrupt" not in KyvvuLangChainHandler.emitted_events


def test_tools_are_mapped_as_in_the_langchain_template() -> None:
    """The handler is shared, so a tool must be recorded the same way in both packages."""
    langchain, langgraph = (
        yaml.safe_load((files(f"kyvvu_{name}.templates") / f"{name}.template.yaml").read_text())
        for name in ("langchain", "langgraph")
    )
    for template in (langchain, langgraph):
        template["context"].pop("kind")
        template["rules"] = [rule for rule in template["rules"] if rule["match"]["event"] == "on_tool_start"]
    assert langgraph["context"] == langchain["context"]
    assert langgraph["rules"] == langchain["rules"]
