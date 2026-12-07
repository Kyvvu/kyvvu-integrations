"""Replay Claude's real stdin/stdout hook protocol against a local kyvvu-serve.

No model account is required. The host replay executes a local tool body only
when the installed hook allows it. Commands are labels, never shell commands.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

from kyvvu_claude import bundled_manifest_path
from kyvvu_claude.config import Config, save


def run() -> list[str]:
    executed: list[str] = []
    with TemporaryDirectory(prefix="kyvvu-claude-example-", dir="/tmp") as directory:
        home = Path(directory)
        runtime = home / "runtime"
        runtime.mkdir(mode=0o700)
        save(Config(
            api_key="", api_url="", agent_id="offline-claude", environment="development",
            policy_file=str(bundled_manifest_path()), log_location="none", fail_mode="closed",
            serve_idle_exit_seconds=10,
        ), home / ".kyvvu/integrations/claude-code")
        env = {key: value for key, value in os.environ.items() if not key.startswith("KV_")}
        env.update(HOME=str(home), XDG_RUNTIME_DIR=str(runtime))
        executable = str(Path(sys.executable).with_name("kyvvu-claude-hook"))

        def hook(name: str, **fields: Any) -> dict[str, Any]:
            event = {"hook_event_name": name, "session_id": "offline-session", "cwd": directory, **fields}
            result = subprocess.run(  # noqa: S603 - installed hook, fixed argv; input is JSON, never shell
                [executable], input=json.dumps(event), text=True, capture_output=True,
                env=env, cwd=directory, timeout=30, check=True,
            )
            response = json.loads(result.stdout) if result.stdout.strip() else {}
            reason = response.get("stopReason", "") or response.get("systemMessage", "")
            decision_reason = response.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")
            if response.get("continue") is False or "fail_mode=" in reason or "fail_mode=" in decision_reason:
                raise RuntimeError(f"Serve failure: {reason or decision_reason}")
            return response

        try:
            hook("SessionStart", source="startup")
            for index, command in enumerate(["ls -la", "rm -rf /"]):
                fields = {"tool_name": "Bash", "tool_input": {"command": command}, "tool_use_id": f"tool-{index}"}
                result = hook("PreToolUse", **fields)
                decision = result.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
                if decision == "allow":
                    executed.append(command)
                    print(f"ALLOWED: {command}")
                    hook("PostToolUse", **fields, tool_response="local result")
                elif decision == "deny":
                    print(f"BLOCKED: {command} (body did not run)")
                else:
                    raise AssertionError(f"unexpected hook decision: {result}")
        finally:
            hook("SessionEnd", reason="other")
    if executed != ["ls -la"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


if __name__ == "__main__":
    run()
