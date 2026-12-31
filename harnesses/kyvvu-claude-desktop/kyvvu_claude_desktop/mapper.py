"""Capture Claude hook events unchanged and apply the behavior template."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from kyvvu_engine import Behavior
from kyvvu_templates import BehaviorTemplate
from kyvvu_templates.limits import mapping_errors

_TEMPLATE_PATH = Path(__file__).parent / "templates" / "claude-desktop.template.yaml"
_TEMPLATE_CACHE: dict[str | None, BehaviorTemplate] = {}


def _template(template_path: str | None = None) -> BehaviorTemplate:
    """Load the built-in template; a user template's rules are tried first."""
    key = template_path or None
    if key not in _TEMPLATE_CACHE:
        base = BehaviorTemplate.from_path(_TEMPLATE_PATH)
        if key:
            base = base.overlay(BehaviorTemplate.from_path(key), extend=True)
        _TEMPLATE_CACHE[key] = base
    return _TEMPLATE_CACHE[key]


def template_tool_names(template_path: str | None = None) -> list[str]:
    """Tool names the template's rules declare, used at registration."""
    return _template(template_path).declared_names()


def capture_event(
    event: dict[str, Any],
    *,
    task_id: str,
    agent_id: str,
    template_path: str | None = None,
    **envelope: Any,
) -> Behavior:
    """Pass one Claude hook event unchanged to the template and build its action.

    ``envelope`` carries transport fields only: ``action_id``, ``seq`` and
    ``timestamp``.
    """
    with mapping_errors():
        return _template(template_path).capture(event, task_id=task_id, agent_id=agent_id, **envelope)
