# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""What a shell command does: the file it writes, the host it calls, the secret it reads.

These functions read the text of the command and do not run it. They miss a path
or host that is built from a variable, an alias or a program.
"""

from __future__ import annotations

import re
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlparse

from kyvvu_templates import limits
from kyvvu_templates.arguments import text
from kyvvu_templates.bounded_regex import compile_pattern
from kyvvu_templates.regex_vm import Match

#: Start of a command: the start of the text, or after white space or an operator.
_START = r"(?<![^\s;&|(`/])"
#: Each way to write a file. In the last two, the file is the last word of the match.
_WRITES = (
    (r">>?\s*([^\s&|;>]+)", False),
    (r"\btee\s+(?:-a\s+)?([^\s&|;>]+)", False),
    (r"\bdd\b.*?\bof=([^\s&|;]+)", False),
    (r"\bsed\s+(?:-\S+\s+)*-i\S*\s+(.+?)(?:\s*(?:[&|;]|$))", True),
    (r"\b(?:cp|mv)\s+(.+?)(?:\s*(?:[&|;]|$))", True),
)
_DIRECTORY_LISTING = r"[ \t]*ls(?:[ \t]+[-A-Za-z0-9_./]+)*[ \t]*"


def _search(pattern: str, value: str, flags: int = 0) -> Match | None:
    return compile_pattern(pattern, flags).search(value)


def is_directory_listing(command: str) -> bool:
    """Return whether *command* is only ``ls``, with or without options and paths."""
    return compile_pattern(_DIRECTORY_LISTING).fullmatch(command) is not None


def shell_write_target(command: str) -> str:
    """Return the file that *command* writes to, with ``>``, ``tee``, ``dd``, ``sed -i``, ``cp`` or ``mv``."""
    for pattern, last_word in _WRITES:
        match = _search(pattern, command)
        found = (match.group(1) or "") if match else ""
        if found:
            return found.split()[-1] if last_word and found.split() else found
    return ""


def secret_class(paths: list[Any], command: str, secret_files: dict[str, Any]) -> str:
    """Return ``secret`` when a path is a secret file or the command reads one, and ``""`` otherwise.

    Args:
        paths: The arguments of a file tool that name a file. Values that are not text are skipped.
        command: The shell command, or ``""`` for another tool.
        secret_files: The definition in the template: ``names`` and ``env`` are regular
            expressions for secret files, ``env_templates`` is one for the exceptions, and
            ``readers`` lists the commands that read a file.
    """
    names, env, exceptions = secret_files["names"], secret_files["env"], secret_files["env_templates"]
    secret = f"(?:{names}|(?!{exceptions}){env})"
    if any(_search(secret + r"(?:$|[\"'])", text(path)) for path in paths):
        return "secret"
    if not command:
        return ""
    argument = rf"[^\s&|;<>]*{secret}(?=[\s\"'`;&|()<>]|$)"
    readers = "|".join(secret_files["readers"])
    reads = "|".join((
        rf"{_START}(?:{readers})(?=\s)[^&|;]*?{argument}",
        rf"(?:^|[;&|(`])\s*\.(?=\s)\s*{argument}",
        rf"{_START}dd(?=\s)[^&|;]*?\bif={argument}",
        rf"(?<!<)<(?!<)\s*{argument}",
        rf"(?<![^\s&|;<>]){argument}.*\|\s*xargs\s+(?:-\S+\s+)*(?:{readers})(?=\s|$)",
        rf"{_START}(?:python[0-9.]*|node|ruby|perl)\s+(?:\S+\s+)*?-\w*[ce]\s.*?{argument}",
    ))
    return "secret" if _search(reads, command, re.IGNORECASE) else ""


def host(value: str) -> str:
    """Return the host name in a URL, and ``""`` for other text."""
    if "://" not in value:
        return ""
    try:
        return urlparse(value).hostname or ""
    except ValueError:
        return ""


def shell_words(value: str) -> list[str]:
    """Split *value* into the words of a shell command, and return ``[]`` for a missing quote."""
    # POSIX shlex.split(comments=False), joining once instead of concatenating.
    words: list[str] = []
    token: list[str] = []
    quote = ""
    escaped = started = False
    for char in value:
        limits.current().tick(iteration=True)
        if escaped:
            if quote == '"' and char not in {'"', "\\"}:
                token.append("\\")
            token.append(char)
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = started = True
        elif quote:
            if char == quote:
                quote = ""
            else:
                token.append(char)
        elif char in {"'", '"'}:
            quote = char
            started = True
        elif char in " \t\r\n":
            if started:
                words.append("".join(token))
                token = []
                started = False
        else:
            token.append(char)
            started = True
    if quote or escaped:
        return []
    if started:
        words.append("".join(token))
    return words


def loopback(value: str) -> bool:
    """Return whether *value* is an IP address of the machine itself."""
    try:
        return ip_address(value).is_loopback
    except ValueError:
        return False


def web_trust(host_name: str) -> str:
    """Return ``internal`` for the machine itself, ``external`` for another host, and ``""`` without one."""
    if not host_name:
        return ""
    return "internal" if host_name.rstrip(".") == "localhost" or loopback(host_name) else "external"


def shell_web_host(command: str) -> str:
    """Return the host of the first URL in *command*, or of a ``curl`` or ``wget`` argument without ``http://``."""
    words = shell_words(command)
    found = next((host(word) for word in words if host(word)), "")
    if found:
        return found
    for index, word in enumerate(words):
        if word.rsplit("/", 1)[-1] in ("curl", "wget"):
            for argument in words[index + 1:]:
                limits.current().tick(iteration=True)
                if not argument.startswith("-") and host("http://" + argument):
                    return host("http://" + argument)
    return ""
