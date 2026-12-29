"""The same tool call has the same properties in every integration.

The list of properties is in the README of kyvvu-templates. A policy reads these
properties, so that one manifest works for every integration.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

PROPERTIES = ("command", "target.resource_type", "target.host", "target.trust", "data.classification")
_FILE = {"target.resource_type": "file"}
_SECRET = {"data.classification": "secret"}
#: The kind of tool, its argument, and the properties that it must have. It has no other one of PROPERTIES.
CALLS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("shell", "make test", {"command": "make test"}),
    ("shell", "echo done > out.txt", {"command": "echo done > out.txt", **_FILE, "target.host": "out.txt"}),
    ("shell", "cat .env", {"command": "cat .env", **_SECRET}),
    ("file", "notes.txt", {**_FILE, "target.host": "notes.txt"}),
    ("file", "config/.env", {**_FILE, "target.host": "config/.env", **_SECRET}),
    ("web", "https://example.test/page", {
        "target.resource_type": "url", "target.host": "https://example.test/page", "target.trust": "external",
    }),
)


def _value(properties: dict[str, Any], path: str) -> Any:
    value: Any = properties
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def check_tool_properties(
    record: Callable[[str, dict[str, Any]], list[Any]], tools: dict[str, tuple[str, str]],
    *, web_host: str = "https://example.test/page",
) -> None:
    """Send every call through an integration and compare the properties of its step.

    Args:
        record: Runs a tool call, with its name and arguments, through the real entry
            point of the integration and returns the recorded steps.
        tools: The name of the tool and of its argument, for ``shell``, ``file`` and ``web``.
        web_host: What ``target.host`` holds for the web address. ACS records only the host name.
    """
    for kind, value, expected in CALLS:
        name, argument = tools[kind]
        steps = [step for step in record(name, {argument: value}) if step.step_name.lower() == name.lower()]
        assert steps, f"{name} is not recorded"
        found = {path: _value(steps[0].properties, path) for path in PROPERTIES}
        wanted = {**expected, "target.host": web_host} if kind == "web" else expected
        assert {path: item for path, item in found.items() if item is not None} == wanted, f"{name}({value!r})"


def check_final_answer(package: Path, replay: Callable[[dict[str, Any], Path], list[Any]], rule: str) -> None:
    """The final answer is a message to the channel ``user``, in every integration that sees it."""
    from .catalogue import load_catalogue, template_path

    case = next(case for case in load_catalogue(package).cases if case.get("rule") == rule)
    steps = replay(case, template_path(package))
    answers = [step for step in steps if step.kind == "step.message" and step.verb == "POST"]
    assert answers and all(_value(step.properties, "message.channel") == "user" for step in answers)
