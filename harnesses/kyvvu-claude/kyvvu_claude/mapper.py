"""Capture Claude Code events unchanged and apply the behavior template."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from kyvvu_engine import ActionKind, Behavior, compliant_action_id
from kyvvu_templates import BehaviorTemplate
from kyvvu_templates.limits import mapping_errors
from kyvvu_templates.expressions import truncate, truncate_dict

_truncate = truncate
_truncate_dict = truncate_dict

_TEMPLATE_PATH = Path(__file__).parent / "templates" / "claude-code.template.yaml"
_TEMPLATE_CACHE: dict[str | None, BehaviorTemplate] = {}
TASK_RESET_PROP_KEY = "kyvvu.task_reset"


def _template(template_path: str | None = None) -> BehaviorTemplate:
    """Resolve a replacement template, retaining the legacy event context."""
    key = template_path or None
    if key not in _TEMPLATE_CACHE:
        base = BehaviorTemplate.from_path(_TEMPLATE_PATH)
        if key:
            base = base.overlay(BehaviorTemplate.from_path(key))
        _TEMPLATE_CACHE[key] = base
    return _TEMPLATE_CACHE[key]


def template_tool_names(template_path: str | None = None) -> list[str]:
    """Names declared by trusted template rules for registration and privacy."""
    return _template(template_path).declared_names()


def map_tool_to_behavior(
    tool_name: str | None,
    tool_input: dict[str, Any],
    task_id: str,
    seq: int,
    agent_id: str = "",
    tool_output: str | None = None,
    template_path: str | None = None,
) -> Behavior:
    """Pass the captured tool call unchanged to the active template."""
    with mapping_errors():
        return _template(template_path).capture(
            {"tool_name": tool_name, "tool_input": tool_input, "tool_output": tool_output},
            task_id=task_id, seq=seq, agent_id=agent_id,
        )


def transcript_timestamp(value: Any) -> datetime:
    """Parse a transcript timestamp as an aware UTC datetime. Never raises.

    Claude Code writes ISO-8601 with a ``Z`` suffix. An offset is converted to
    UTC. **A timestamp without an offset is taken to be UTC**: the transcript
    is written in UTC, and the engine refuses a naive datetime, so passing it
    through would fail the step. Anything that is not a parseable ISO-8601
    string falls back to now, in UTC.

    Args:
        value: The transcript entry's ``timestamp`` value.

    Returns:
        An aware datetime in UTC.
    """
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00", 1) if value.endswith("Z") else value)
        except ValueError:
            return datetime.now(timezone.utc)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def make_llm_call_behavior(
    llm_call: dict[str, Any], task_id: str, seq: int, agent_id: str = "",
) -> Behavior:
    """Pass captured transcript metadata to the template, preserving identity."""
    with mapping_errors():
        raw_action_id = llm_call.get("action_id")
        action_id = (
            compliant_action_id(raw_action_id)
            if raw_action_id is not None and raw_action_id != ""
            else "llm:" + uuid4().hex
        )
        return _template().capture(
            {"event": "llm_call", "llm_call": llm_call},
            task_id=task_id, seq=seq, agent_id=agent_id, action_id=action_id,
            timestamp=transcript_timestamp(llm_call.get("timestamp")),
        )


def make_task_behavior(
    kind: ActionKind, task_id: str, seq: int, agent_id: str = "",
    properties: dict[str, Any] | None = None,
) -> Behavior:
    """Pass a captured lifecycle boundary and its properties to the template."""
    with mapping_errors():
        return _template().capture(
            {"event": "task_boundary", "kind": kind.value, "properties": properties},
            task_id=task_id, seq=seq, agent_id=agent_id,
        )

# Compatibility for callers inspecting the shared secret-file definition.
_SECRET_FILES = _template()._data["context"]["secret_files"]
_SECRET_FILE = _SECRET_FILES["names"]
_ENV_FILE = _SECRET_FILES["env"]
_ENV_TEMPLATE = _SECRET_FILES["env_templates"]


def make_internal_behavior(
    event: str, task_id: str, seq: int, agent_id: str = "", name: str = "",
) -> Behavior:
    """Capture transport-only approval and refusal events through the template."""
    return _template().capture(
        {"event": event, "name": name}, task_id=task_id, seq=seq, agent_id=agent_id,
    )
