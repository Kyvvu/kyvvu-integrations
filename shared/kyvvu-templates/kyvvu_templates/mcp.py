# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The verb of a tool, derived from its name.

MCP does not say whether a tool reads or writes, so the verb is a heuristic
over the tool's name. The name is split into words -- at ``_``, ``.``, ``/``,
``-``, ``:`` and camelCase boundaries, case-insensitively -- and the first word
on the write list decides the verb. So ``add_comment``, ``github_add_comment``
and ``mcp__github__add_comment`` are all writes, because ``add`` starts the
name or follows a separator. A name with no word on the list is a read
(``GET``). A manifest or template overlay can reclassify a specific tool.

This is the one list: protocol mappers call
:func:`derive_mcp_verb`, so callers classify a tool the same way.

:func:`tool_verb` is the function of that name in template expressions. It uses
the same write list, but a name with no known word is a ``POST``: a tool such
as ``python_repl`` must not pass as a read.
"""

from __future__ import annotations

import re

from kyvvu_engine import Verb

#: Each write word, and the engine verb for what it does to its target.
_WRITE_WORDS: dict[str, Verb] = {
    **dict.fromkeys(("delete", "remove"), Verb.DELETE),
    **dict.fromkeys(
        ("update", "patch", "set", "edit", "rename", "move", "put"), Verb.PATCH
    ),
    **dict.fromkeys(
        (
            "write", "create", "add", "push", "post", "send", "upload", "comment",
            "publish", "merge", "submit", "share", "reply", "assign", "invite",
            "transfer", "fork", "star", "append", "insert", "upsert", "save",
            "store", "commit", "deploy", "execute", "run", "trigger",
        ),
        Verb.POST,
    ),
}

#: With no write word in the name, one of these makes the tool a read.
_READ_WORDS = frozenset({
    "fetch", "find", "get", "glob", "grep", "list", "lookup", "ls", "read", "search",
})

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[^a-z0-9]+")


def _words(tool_name: str) -> list[str]:
    return _SEPARATORS.split(_CAMEL_BOUNDARY.sub("_", tool_name).lower())


def _write_verb(words: list[str]) -> Verb | None:
    return next((_WRITE_WORDS[w] for w in words if w in _WRITE_WORDS), None)


def derive_mcp_verb(tool_name: str) -> Verb:
    """Return the verb of the MCP tool called *tool_name*.

    Args:
        tool_name: The tool's name, bare (``add_comment``) or namespaced
            (``mcp__github__add_comment``, ``github_add_comment``).

    Returns:
        The verb of the first word of the name on the write list, or
        ``Verb.GET`` when no word is on it.
    """
    return _write_verb(_words(tool_name)) or Verb.GET


def tool_verb(tool_name: str) -> Verb:
    """Return the verb of the tool called *tool_name*, or ``POST`` when its name does not say."""
    words = _words(tool_name)
    default = Verb.POST if _READ_WORDS.isdisjoint(words) else Verb.GET
    return _write_verb(words) or default
