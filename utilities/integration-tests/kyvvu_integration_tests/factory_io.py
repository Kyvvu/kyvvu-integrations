"""Boundary checks and exclusive output for the factory's draft evidence."""
from pathlib import Path
from typing import Any

import yaml


def records(value: Any, label: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f"{label}: expected a list of mappings")
    return value


def text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}: expected a nonempty string")
    return value


def unique_events(value: Any) -> list[dict[str, Any]]:
    events = records(value, "events")
    names = [text(event.get("name"), "event name") for event in events]
    if len(set(names)) != len(names):
        raise ValueError("event names must be unique")
    return events


def write_new(path: Path, data: dict[str, Any]) -> None:
    serialized = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(serialized)
