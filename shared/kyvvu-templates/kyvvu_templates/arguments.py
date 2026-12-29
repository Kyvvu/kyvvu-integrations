# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Read the arguments of a tool, and other fields of an event, whatever their type.

An event comes from outside, so a field can be missing or have another type than
its documentation says. These functions return an empty value then, so that a
template needs no condition of its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from kyvvu_templates import limits
from kyvvu_templates.merge import deep_merge

#: The arguments that hold a command or code, by name.
_COMMAND_ARGUMENTS = ("command", "commands", "cmd", "code", "python_code", "script", "query")
#: The largest integer that JSON readers keep exact.
_MAX_SAFE_INTEGER = 9007199254740991


def mapping(value: Any) -> dict[Any, Any]:
    """Return *value* when it is a dict, and ``{}`` otherwise."""
    return value if isinstance(value, dict) else {}


def items(value: Any) -> list[Any]:
    """Return *value* when it is a list, and ``[]`` otherwise."""
    return value if isinstance(value, list) else []


def text(value: Any) -> str:
    """Return *value* when it is a string, and ``""`` otherwise."""
    return value if isinstance(value, str) else ""


def count(value: Any) -> int:
    """Return *value* when it is a whole number from 0 to the largest exact JSON integer, and 0 otherwise."""
    valid = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_SAFE_INTEGER
    return value if valid else 0


def optional(key: str, value: Any) -> dict[str, Any]:
    """Return ``{key: value}``, or ``{}`` when *value* is empty, to unpack into a mapping."""
    return {key: value} if value else {}


def only_if(condition: Any, value: Any) -> Any:
    """Return *value* when *condition* is true, and ``None`` otherwise."""
    return value if condition else None


def merged(*parts: dict[str, Any] | None) -> dict[str, Any]:
    """Merge *parts* into one dict, with the dicts inside them; a later part wins, and ``None`` is skipped."""
    result: dict[str, Any] = {}
    for part in parts:
        result = deep_merge(result, part or {})
    return result


def without_keys(value: Any, keys: list[str]) -> Any:
    """Return the dict *value* without *keys*; return any other value unchanged."""
    return {key: item for key, item in value.items() if key not in keys} if isinstance(value, dict) else value


def first_key(value: dict[str, Any], keys: list[str]) -> dict[str, Any] | None:
    """Return ``{key: value[key]}`` for the first of *keys* that *value* has, and ``None`` without one."""
    return next(({key: value[key]} for key in keys if key in value), None)


def first_argument(arguments: Any, names: list[str] | None = None) -> str:
    """Return the first argument in *names* that is text, or the first text in it when it is a list.

    Without *names*, every argument counts, in the order of the call.
    """
    arguments = mapping(arguments)
    values = arguments.values() if names is None else (arguments.get(name) for name in names)
    for value in values:
        limits.current().tick(iteration=True)
        found = next((item for item in items(value) if text(item)), "") if isinstance(value, list) else text(value)
        if found:
            return str(found)
    return ""


def _join(separator: str, parts: Iterable[Any]) -> str:
    result = separator.join(limits.stringify(part) for part in parts)
    limits.current().allocate(len(result))
    return result


def _command(name: str, value: str | list[Any]) -> str:
    if isinstance(value, str):
        return value
    # commands=["cd app", "ls"] holds two commands, and command=["rm", "-r", "app"] the words of one.
    return _join(" " if name in ("command", "cmd") else "; ", value)


def command_text(arguments: Any) -> str:
    """Return the command or code in the *arguments* of a tool; several commands are joined with ``; ``.

    The argument is found by its name, such as ``command`` or ``code``. A tool with
    other names has it in its only argument that is text or a list. When that is not
    clear, the result is the text of all arguments, so that no policy misses one.
    """
    if not arguments:
        return ""
    if not isinstance(arguments, dict):
        return _command("", arguments) if isinstance(arguments, str | list) else limits.stringify(arguments)
    usable = {name: value for name, value in arguments.items() if value and isinstance(value, str | list)}
    named = [_command(name, usable[name]) for name in _COMMAND_ARGUMENTS if name in usable]
    # run(command="rm", args=["-rf", "/"]) gives the words after the command in another argument.
    rest = [_command("command", usable[name]) for name in ("args", "arguments") if name in usable]
    if named and rest:
        named = [_join(" ", [named[0], *rest]), *named[1:]]
    if not named and len(usable) == 1:
        named = [_command(name, value) for name, value in usable.items()]
    return _join("; ", named) if named else limits.stringify(arguments)


def wrapped_values(arguments: dict[str, Any]) -> dict[str, Any]:
    """Return ``{name: value}`` for arguments that an event wraps as ``{name: {"value": value}}``."""
    return {name: item["value"] if isinstance(item, dict) and "value" in item else item
            for name, item in arguments.items()}


def wrapped_origins(arguments: dict[str, Any]) -> list[str]:
    """Return where the values of wrapped arguments came from, by ``provenance.origin``, sorted."""
    origins = {text(mapping(mapping(item).get("provenance")).get("origin")) for item in arguments.values()}
    return sorted(origins - {""})


def wrapped_text(outputs: list[Any]) -> str:
    """Return the outputs of a tool, wrapped or plain, as lines of text."""
    return _join("\n", (item["value"] if isinstance(item, dict) else item
                        for item in outputs if isinstance(item, str) or "value" in mapping(item)))
