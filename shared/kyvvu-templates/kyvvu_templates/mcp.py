# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The verb of a tool, derived from its name or from the SQL it runs.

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
as ``python_repl`` must not pass as a read. :func:`sql_verb` is the function for
a tool that runs SQL.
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

#: A name that starts with one of these, and has no write word, is a read.
_READ_WORDS = frozenset({
    "fetch", "find", "get", "glob", "grep", "list", "lookup", "ls", "read", "search",
})

#: The words of a SQL statement, in the order in which they decide its verb.
_SQL_WORDS: dict[Verb, frozenset[str]] = {
    Verb.DELETE: frozenset({"delete", "drop", "truncate"}),
    Verb.PATCH: frozenset({"update", "alter", "merge"}),
    Verb.POST: frozenset({
        "insert", "create", "grant", "revoke", "call", "exec", "execute", "into", "copy", "load", "attach",
        "rename", "replace", "set", "kill", "shutdown", "vacuum", "reindex", "refresh", "lock", "detach", "pragma", "do",
    }),
    Verb.GET: frozenset({"select", "show", "describe", "explain"}),
}
#: White space as it appears in the text of a Python dict.
_ESCAPED_SPACE = re.compile(r"\\(?:[nrt]|x[0-9a-f]{2})")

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
    """Return the verb of the tool called *tool_name*, or ``POST`` when its name does not say.

    A read word counts only at the start: ``cancel_search`` is a ``POST``. So is
    ``search_and_refund``, because its second action may be an unknown write.
    """
    words = _words(tool_name)
    is_read = words[0] in _READ_WORDS and {"and", "or", "then"}.isdisjoint(words)
    return _write_verb(words) or (Verb.GET if is_read else Verb.POST)


def sql_verb(text: str) -> Verb:
    """Return the verb of the SQL in *text*, or ``POST`` when no word of it is known.

    Args:
        text: The whole input of a tool, such as ``{'query': 'SELECT 1'}``. Every
            word counts, also in a string or in an argument the tool does not
            have, so extra text cannot hide a write word.
    """
    text = _ESCAPED_SPACE.sub(" ", text.lower())
    # Without digits, because MySQL runs a comment such as /*!50000DROP ... */.
    words = set(re.findall(r"[^\W\d]+", text))
    verb = next((verb for verb, known in _SQL_WORDS.items() if not known.isdisjoint(words)), Verb.POST)
    # A second statement may start with a word that is not on the list, such as ANALYZE.
    return Verb.POST if verb is Verb.GET and re.search(r";\s*[\w/(-]", text) else verb
