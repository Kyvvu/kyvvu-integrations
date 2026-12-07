"""Capture ACS hooks unchanged and apply the shared behaviour-template API."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

from kyvvu_engine import Behavior
from kyvvu_templates import BehaviorTemplate
from kyvvu_templates.limits import mapping_errors

from kyvvu_acs.acs.decider import Hook

TEMPLATE_PATH = Path(str(resources.files("kyvvu_acs") / "templates" / "acs.template.yaml"))
_TEMPLATE = BehaviorTemplate.from_path(TEMPLATE_PATH)


def declared_tool_names(template: BehaviorTemplate | None = None) -> list[str]:
    """Literal names declared by trusted template rules."""
    return (template if template is not None else _TEMPLATE).declared_names(lowercase=True)


def load_acs_template() -> BehaviorTemplate:
    """Load the bundled template through the shared loader."""
    return BehaviorTemplate.from_path(TEMPLATE_PATH)


def merge_overlay_template(overlay: dict[str, Any]) -> BehaviorTemplate:
    """Prepend user rules through the shared overlay function."""
    return load_acs_template().overlay(overlay, extend=True)


def is_message_trigger(payload: dict[str, Any]) -> bool:
    """Ask the template whether this activation carries a user message."""
    with mapping_errors():
        return bool(_TEMPLATE.prepare_context({"payload": payload})["message_trigger"])


def to_behavior(
    hook: Hook,
    template: BehaviorTemplate | None = None,
    *,
    task_id: str,
    seq: int,
    agent_id: str | None = None,
    lifecycle: str = "",
    parent_task_id: str | None = None,
) -> Behavior:
    """Pass every hook field and its unchanged payload to the active template."""
    with mapping_errors():
        active = _TEMPLATE.overlay(template) if template is not None else _TEMPLATE
        return active.capture(
            {**asdict(hook), "lifecycle": lifecycle, "parent_task_id": parent_task_id},
            task_id=task_id, seq=seq,
            agent_id=hook.agent_id if agent_id is None else agent_id,
            timestamp=datetime.fromisoformat(hook.timestamp),
        )


def to_gate(
    hook: Hook, template: BehaviorTemplate | None = None, *, task_id: str, seq: int,
    agent_id: str, request_id: str, decision: str | None,
) -> Behavior:
    """Capture the host's approval answer without assigning it an action kind."""
    active = _TEMPLATE.overlay(template) if template is not None else _TEMPLATE
    return active.capture(
        {"event": "native_gate", "request_id": request_id, "agent_id": hook.agent_id, "decision": decision},
        agent_id=agent_id, task_id=task_id, seq=seq,
        timestamp=datetime.fromisoformat(hook.timestamp), action_id=f"{request_id}.gate",
    )
