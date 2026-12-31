"""Shared helpers: the real service on a real engine, offline."""
from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from kyvvu_engine import Behavior, KyvvuRunner, KyvvuSettings

from kyvvu_claude_desktop import mapper
from kyvvu_claude_desktop.config import Config
from kyvvu_claude_desktop.sessions import Conversations

SESSION = "contract-session"


class Recording:
    """The service on a local engine, keeping every step that the engine received."""

    def __init__(self, policies: list[dict[str, Any]] | None = None, **config: Any) -> None:
        self.runner = KyvvuRunner(settings=KyvvuSettings(
            api_key="", api_url="", policies=policies or [], policy_file="", log_location="none",
            incident_location="none", sweep_enabled=False,
        ))
        self.started: list[Behavior] = []
        self.recorded: list[Behavior] = []
        evaluate, record = self.runner.evaluate, self.runner.record

        def begin(behavior: Behavior, context: Any = None) -> Any:
            self.started.append(behavior)
            return evaluate(behavior, context)

        def keep(behavior: Behavior, context: Any = None) -> Any:
            self.recorded.append(behavior)
            return record(behavior, context)

        self.runner.evaluate = begin  # type: ignore[method-assign]
        self.runner.record = keep  # type: ignore[method-assign]
        self.service = Conversations(self.runner, Config(environment="development", **config))

    def send(self, name: str, **fields: Any) -> dict[str, Any]:
        """Send one event; returns the answer to Claude."""
        return self.service.handle({"session_id": SESSION, "hook_event_name": name, **fields})

    def tool(self, name: str, call: str = "call-1", **arguments: Any) -> None:
        fields = {"tool_name": name, "tool_input": arguments, "tool_use_id": call}
        self.send("PreToolUse", **fields)
        self.send("PostToolUse", **fields, tool_response="done")

    def history(self) -> list[Behavior]:
        """What the engine holds for the first task, including the calls that it refused."""
        return list(self.runner._engine.get_history(self.recorded[0].task_id))

    def tasks(self) -> list[list[str]]:
        """The kinds of the steps, per task."""
        tasks: dict[str, list[str]] = {}
        for step in self.recorded:
            tasks.setdefault(step.task_id, []).append(step.kind.value)
        return list(tasks.values())

    def close(self) -> None:
        self.runner.stop()


def replay(case: dict[str, Any], template_path: Path) -> list[Behavior]:
    """Send the captured hook events to the service and return the steps that the engine received."""
    with patch.object(mapper, "_TEMPLATE_PATH", template_path), patch.object(mapper, "_TEMPLATE_CACHE", {}):
        recording = Recording(case["input"].get("policies"))
        try:
            for event in copy.deepcopy(case["input"]["events"]):
                if event.pop("oversize", False):
                    event["tool_input"]["command"] = "x" * 300_000
                if entries := event.pop("transcript", None):
                    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
                        handle.writelines(json.dumps(entry) + "\n" for entry in entries)
                    event["transcript_path"] = handle.name
                recording.service.handle(event)
            return [*recording.recorded, *recording.started]
        finally:
            recording.close()
