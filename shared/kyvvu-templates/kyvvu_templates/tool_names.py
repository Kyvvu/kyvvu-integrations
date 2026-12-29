# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""What kind of tool a framework tool is, and the parts of an MCP tool's name.

The first three functions go by the name of the tool, in upper or lower case. A
tool with a name that is not listed here is an ordinary tool; a rule in the
template gives it another kind.
"""

from __future__ import annotations

import re

#: Tools that run a shell command.
_SHELL_TOOL = re.compile(
    r"(?:bash|shell|terminal)(?:_tool)?|(?:execute|exec|run)_(?:bash|command|commands|shell|shell_command)",
    re.IGNORECASE,
)
#: Tools that run code in a programming language.
_CODE_TOOL = re.compile(
    r"python_repl(?:_ast)?|(?:code|python)_interpreter(?:_tool)?"
    r"|(?:execute|exec|run)(?:_(?:code|javascript|python|python_code|script))?",
    re.IGNORECASE,
)
#: Tools that run a SQL statement.
_SQL_TOOL = re.compile(
    r"sql_db_query|query_sql_db|nl2sql(?:_tool)?|(?:execute|run|query)_(?:sql|database|db)(?:_query)?",
    re.IGNORECASE,
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[^a-z0-9]+")


def name_words(name: str) -> list[str]:
    """Return the words of *name*, split at punctuation and camelCase, in lower case."""
    return _SEPARATORS.split(_CAMEL_BOUNDARY.sub("_", name).lower())


def is_shell_tool(name: str) -> bool:
    """Return whether the tool called *name* runs a shell command, such as ``terminal``."""
    return _SHELL_TOOL.fullmatch(name) is not None


def is_code_tool(name: str) -> bool:
    """Return whether the tool called *name* runs code, such as ``python_repl``."""
    return _CODE_TOOL.fullmatch(name) is not None


def is_sql_tool(name: str) -> bool:
    """Return whether the tool called *name* runs a SQL statement, such as ``sql_db_query``."""
    return _SQL_TOOL.fullmatch(name) is not None


def mcp_server(name: str) -> str:
    """Return ``github`` for ``mcp__github__add_comment``, and ``unknown`` without a server."""
    parts = name.split("__", 2)
    return parts[1] if len(parts) > 1 else "unknown"


def mcp_tool(name: str) -> str:
    """Return ``add_comment`` for ``mcp__github__add_comment``, and ``unknown`` without a tool."""
    parts = name.split("__", 2)
    return parts[2] if len(parts) > 2 else "unknown"


def mcp_verb(name: str, write_words: dict[str, str]) -> str:
    """Return the verb of the first word of *name* in *write_words*, and ``GET`` without one."""
    return next((write_words[word] for word in name_words(name) if word in write_words), "GET")
