"""Read LLM call metadata from the Claude Code session transcript.

The transcript is a JSONL file at the path provided by Claude Code in
every hook event. Each ``type: "assistant"`` entry with ``message.usage``
represents one LLM API call.

Privacy note: only metadata is extracted (model name, token counts, stop
reason, proposed tool names). Conversation content (prompt text, response
text, thinking blocks) is never captured or sent to the Kyvvu API.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from kyvvu_engine import compliant_action_id

logger = logging.getLogger(__name__)


def iter_tool_uses(transcript_path: str | Path) -> Iterator[dict[str, Any]]:
    """Yield each ``tool_use`` block in a transcript, in order.

    Used by ``kyvvu-claude report`` to replay a past session through the
    mapper and engine. The file is read **line by line** rather than loaded
    whole, so a report over a thousand long transcripts holds one line in memory
    at a time — the file never materialises as one string or one list.

    A malformed line, a non-assistant entry, or a block without a ``name`` is
    skipped; nothing here raises, because a report over the developer's own
    transcripts must survive whatever Claude Code happened to write. A line
    that is valid JSON but not an object is skipped with a warning, since no
    Claude Code version writes one.

    Args:
        transcript_path: Path to the JSONL transcript file.

    Yields:
        Dicts with keys ``name`` (the tool name, a string), ``input`` (the tool
        input dict), ``id`` (the ``tool_use`` block's id, or ``""``) and ``cwd``
        (the working directory the entry was written in, or ``""`` when the
        entry carries none). The ``cwd`` lets a replay evaluate each session
        against its own project root rather than the caller's. ``timestamp``
        is the entry's own, or ``""``; it orders a sub-agent's calls among its
        parent session's.
    """
    path = Path(transcript_path)
    try:
        handle = path.open(encoding="utf-8")
    except OSError:
        return
    with handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                logger.warning(
                    "Skipping a line of %s that is JSON but not an object: %.80s",
                    path, line.strip(),
                )
                continue
            if entry.get("type") != "assistant":
                continue
            message = entry.get("message")
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if not isinstance(content, list):
                continue
            cwd = entry.get("cwd")
            timestamp = entry.get("timestamp")
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = block.get("name")
                if not isinstance(name, str) or not name:
                    continue
                tool_input = block.get("input")
                yield {
                    "name": name,
                    "input": tool_input if isinstance(tool_input, dict) else {},
                    "id": block.get("id") if isinstance(block.get("id"), str) else "",
                    "cwd": cwd if isinstance(cwd, str) else "",
                    "timestamp": timestamp if isinstance(timestamp, str) else "",
                }


def read_new_llm_calls(
    transcript_path: str | Path,
    lines_already_read: int,
) -> tuple[list[dict[str, Any]], int]:
    """Read new LLM calls from the transcript since last check.

    Args:
        transcript_path: Path to the JSONL transcript file.
        lines_already_read: Number of lines already processed (skip these).

    Returns:
        Tuple of (list of LLM call metadata dicts, new total lines read).
        Each dict has keys: ``model``, ``input_tokens``, ``output_tokens``,
        ``cache_read_tokens``, ``cache_creation_tokens``, ``stop_reason``,
        ``timestamp``, ``tool_names``, ``action_id``. ``action_id`` is derived
        by :func:`llm_call_action_id` from the entry's ``uuid``, so the same
        entry always yields the same id, even when it is read again or copied
        into another transcript.
    """
    path = Path(transcript_path)
    if not path.exists():
        return [], lines_already_read

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        logger.debug("Failed to read transcript at %s", transcript_path)
        return [], lines_already_read

    new_lines = lines[lines_already_read:]
    total_lines = len(lines)

    llm_calls: list[dict[str, Any]] = []

    for offset, line in enumerate(new_lines):
        if not line.strip():
            continue
        try:
            entry: dict[str, Any] = json.loads(line)
        except json.JSONDecodeError:
            continue

        if entry.get("type") != "assistant":
            continue

        message: dict[str, Any] = entry.get("message", {})
        usage: dict[str, Any] | None = message.get("usage")
        if not usage:
            continue  # Not a real LLM call (no usage = no API call)

        # Extract tool names proposed in this turn
        content: list[Any] = message.get("content", [])
        tool_names = [
            block.get("name", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "tool_use"
        ]

        llm_calls.append({
            "model": message.get("model", "unknown"),
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cache_read_tokens": usage.get("cache_read_input_tokens", 0),
            "cache_creation_tokens": usage.get("cache_creation_input_tokens", 0),
            "stop_reason": message.get("stop_reason"),
            "timestamp": entry.get("timestamp"),
            "tool_names": tool_names,
            "action_id": llm_call_action_id(
                entry.get("uuid"), path, lines_already_read + offset,
            ),
        })

    return llm_calls, total_lines


def llm_call_action_id(entry_uuid: Any, transcript_path: str | Path, line_index: int) -> str:
    """The deterministic ``action_id`` of the LLM call on one transcript line.

    The transcript entry's own ``uuid`` is its stable identity: Claude Code
    writes one per line, so two lines of one API response still get distinct
    ids. The ``llm:`` prefix keeps the namespace apart from tool-call ids. An
    entry without a usable ``uuid`` falls back to a digest of the transcript
    path and the line's index, which the append-only transcript keeps stable.
    Never raises.

    Args:
        entry_uuid: The transcript entry's ``uuid`` value, of any type.
        transcript_path: The transcript file the line was read from.
        line_index: The line's 0-based index in that file.

    Returns:
        A valid ``action_id``.
    """
    if isinstance(entry_uuid, str) and entry_uuid:
        action_id: str = compliant_action_id("llm:" + entry_uuid)
        return action_id
    digest = hashlib.sha256(f"{transcript_path}\n{line_index}".encode("utf-8", "surrogatepass"))
    return "llm:line-" + digest.hexdigest()[:32]
