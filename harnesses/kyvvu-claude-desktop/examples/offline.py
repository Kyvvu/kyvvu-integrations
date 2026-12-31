"""Replay a short conversation through the plugin and print what Kyvvu logged.

No account, model or network is needed. The packaged hook is run the way Claude
runs it, against a local Kyvvu process.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from kyvvu_claude_desktop import plugin_source_path, serve_process
from kyvvu_claude_desktop.config import Config, save

HOOK = plugin_source_path() / "hooks" / "hook.py"
CALL = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}, "tool_use_id": "call-1"}
EVENTS = [
    {"hook_event_name": "UserPromptSubmit", "prompt": "Which files are here?"},
    {"hook_event_name": "PreToolUse", **CALL},
    {"hook_event_name": "PostToolUse", **CALL, "tool_response": {"stdout": "notes.md"}, "duration_ms": 3},
    {"hook_event_name": "Stop", "last_assistant_message": "There is one file, notes.md."},
]


def run() -> list[str]:
    """Return the kinds of the logged steps."""
    with TemporaryDirectory(prefix="kyvvu-", dir="/tmp") as directory:
        root = Path(directory)
        save(Config(environment="development"), root)
        environment = {**os.environ, "CLAUDE_CODE_ENTRYPOINT": "example", "KYVVU_CLAUDE_DESKTOP_DIR": directory}
        with open(root / "serve.log", "w", encoding="utf-8") as output:
            process = subprocess.Popen(  # noqa: S603 - this interpreter
                [sys.executable, "-m", "kyvvu_claude_desktop", "serve"], env=environment, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 20
            while not serve_process.socket_path(root).exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            for event in EVENTS:
                subprocess.run(  # noqa: S603 - this interpreter
                    [sys.executable, str(HOOK)], input=json.dumps({"session_id": "offline", **event}), text=True,
                    env=environment, check=True, capture_output=True)
            trace = root / "trace.jsonl"
            while not trace.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            process.terminate()
            process.wait()
        steps = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    for step in steps:
        print(f"{step['kind']:14}{step['step_name']}")
    return [step["kind"] for step in steps]


if __name__ == "__main__":
    run()
