"""Replay a short conversation through the plugin and print what Kyvvu answered to each tool call.

No account, model or network is needed. The packaged hook is run the way Claude
runs it, against a local Kyvvu process with the example manifest.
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
MANIFEST = plugin_source_path().parent / "manifests" / "example.yaml"
CALLS = [
    {"tool_name": "Read", "tool_input": {"file_path": "notes.md"}, "tool_use_id": "call-1"},
    {"tool_name": "Bash", "tool_input": {"command": "rm notes.md"}, "tool_use_id": "call-2"},
]


def run() -> list[str]:
    """Return the tools that ran."""
    ran = []
    with TemporaryDirectory(prefix="kyvvu-", dir="/tmp") as directory:
        root = Path(directory)
        save(Config(environment="development", policy_file=str(MANIFEST)), root)
        environment = {**os.environ, "CLAUDE_CODE_ENTRYPOINT": "example", "KYVVU_CLAUDE_DESKTOP_DIR": directory}
        with open(root / "serve.log", "w", encoding="utf-8") as output:
            process = subprocess.Popen(  # noqa: S603 - this interpreter
                [sys.executable, "-m", "kyvvu_claude_desktop", "serve"], env=environment, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 20
            while not serve_process.socket_path(root).exists() and time.monotonic() < deadline:
                time.sleep(0.05)

            def hook(name: str, **fields: object) -> dict[str, dict[str, str]]:
                done = subprocess.run(  # noqa: S603 - this interpreter
                    [sys.executable, str(HOOK)], text=True, env=environment, check=True, capture_output=True,
                    input=json.dumps({"session_id": "offline", "hook_event_name": name, **fields}))
                return dict(json.loads(done.stdout))

            hook("UserPromptSubmit", prompt="Read my notes and delete them")
            for call in CALLS:
                answer = hook("PreToolUse", **call).get("hookSpecificOutput")
                if answer is None:
                    ran.append(str(call["tool_name"]))
                    print(f"ALLOWED: {call['tool_name']}")
                    hook("PostToolUse", **call, tool_response="done")
                else:  # nobody is here to approve it
                    print(f"BLOCKED: {call['tool_name']} ({answer['permissionDecisionReason']})")
            hook("Stop", last_assistant_message="I read your notes. I did not delete them.")
        finally:
            process.terminate()
            process.wait()
    return ran


if __name__ == "__main__":
    run()
