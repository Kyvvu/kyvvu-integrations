"""Read the conversation file that Claude Code writes, when there is one.

Hooks do not report model calls, and no hook runs for the messages before the
first tool call. Both are in the transcript.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _blocks(entry: dict[str, Any]) -> list[dict[str, Any]]:
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _text(entry: dict[str, Any]) -> str:
    return "\n".join(str(block.get("text") or "") for block in _blocks(entry) if block.get("type") == "text").strip()


class Transcript:
    """Follows one transcript and returns what was added since the last read."""

    def __init__(self) -> None:
        self.found = False
        self.offset = 0
        self.seen: set[str] = set()
        self.call: dict[str, Any] | None = None

    def _entries(self, path: Path) -> list[dict[str, Any]]:
        try:
            with path.open("rb") as handle:
                handle.seek(self.offset)
                data = handle.read()
        except OSError:
            return []
        self.found = True
        complete = data[:data.rfind(b"\n") + 1]  # the last line can still be written
        self.offset += len(complete)
        entries = []
        for line in complete.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and not entry.get("isSidechain") and not entry.get("isMeta"):
                entries.append(entry)
        return entries

    def read(self, path: str) -> list[dict[str, Any]]:
        """Return the new user messages and model calls as events, in order.

        One model call is written as several lines with the same message id. A
        call is returned when the next entry shows that it is complete.
        """
        events: list[dict[str, Any]] = []
        for entry in self._entries(Path(path)) if path else []:
            if entry.get("type") == "assistant":
                self._add(entry, events)
            elif entry.get("type") == "user":
                events += self.finish()
                if any(block.get("type") == "tool_result" for block in _blocks(entry)):
                    events.append({"hook_event_name": "transcript_tool_result"})
                elif text := _text(entry):
                    events.append({
                        "hook_event_name": "transcript_message", "text": text, "timestamp": entry.get("timestamp"),
                    })
        return events

    def _add(self, entry: dict[str, Any], events: list[dict[str, Any]]) -> None:
        message = entry["message"] if isinstance(entry.get("message"), dict) else {}
        name = str(message.get("id") or entry.get("uuid") or "")
        if name in self.seen:
            return
        if self.call is None or self.call["id"] != name:
            events += self.finish()
            self.call = {"hook_event_name": "model_call", "id": name, "timestamp": entry.get("timestamp"),
                         "text": "", "tool_names": []}
        self.call["model"] = message.get("model")
        self.call["usage"] = message.get("usage")
        self.call["stop_reason"] = message.get("stop_reason")
        self.call["text"] = "\n".join(part for part in (self.call["text"], _text(entry)) if part)
        self.call["tool_names"] += [
            str(block.get("name")) for block in _blocks(entry) if block.get("type") == "tool_use"]

    def finish(self) -> list[dict[str, Any]]:
        """Return the model call that is being collected, if any."""
        call, self.call = self.call, None
        if call is None:
            return []
        self.seen.add(call["id"])
        return [call]
