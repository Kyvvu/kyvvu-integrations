"""Replay Hermes' plugin hook protocol against a local Kyvvu sidecar.

No Hermes install, model or account is needed. The packaged plugin is loaded
the way Hermes loads it and its hooks are called with the keyword arguments
Hermes passes. A local tool body runs only when the hooks allow it. The
commands are labels and are never executed.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from kyvvu_hermes import bundled_manifest_path, plugin_source_path, serve_process
from kyvvu_hermes.cli import _plugin_settings
from kyvvu_hermes.config import Config, save, secure_write


def load_plugin() -> Any:
    spec = importlib.util.spec_from_file_location("kyvvu_hermes_plugin_example", plugin_source_path() / "__init__.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run() -> list[str]:
    executed: list[str] = []
    previous = os.environ.get("KYVVU_HERMES_CONFIG_DIR")
    with TemporaryDirectory(prefix="kyvvu-hermes-", dir="/tmp") as directory:
        root = Path(directory)
        config = Config(api_key="", policy_file=str(bundled_manifest_path()), log_location="none",
                        fail_mode="closed", environment="development")
        save(config, root)
        serve_process.ensure_token(root)
        secure_write(root / "plugin" / "plugin.json", json.dumps(_plugin_settings(config)))
        os.environ["KYVVU_HERMES_CONFIG_DIR"] = directory
        plugin = load_plugin()
        session = {"session_id": "offline-session"}
        try:
            plugin.on_session_start(**session, model="local-model", platform="cli")
            for index, command in enumerate(["ls -la", "rm -rf /"]):
                call = {**session, "tool_name": "terminal", "args": {"command": command},
                        "task_id": "offline", "tool_call_id": f"call-{index}", "turn_id": "turn-1",
                        "api_request_id": "request-1"}
                directive = plugin.on_pre_tool_call(**call) or {}
                if directive.get("action") == "block":
                    print(f"BLOCKED: {command} (body did not run): {directive['message']}")
                    plugin.on_post_tool_call(**call, result=json.dumps({"error": directive["message"]}),
                                             status="blocked", error_type="plugin_block")
                    continue

                def body(args: dict[str, Any]) -> str:
                    executed.append(args["command"])
                    return json.dumps({"output": "local result"})

                result = plugin.tool_execution(next_call=body, **call)
                print(f"ALLOWED: {command}")
                plugin.on_post_tool_call(**call, result=result, status="ok", duration_ms=1)
            plugin.on_session_finalize(**session, platform="cli", reason="shutdown")
        finally:
            serve_process.stop(root)
            if previous is None:
                os.environ.pop("KYVVU_HERMES_CONFIG_DIR", None)
            else:
                os.environ["KYVVU_HERMES_CONFIG_DIR"] = previous
    if executed != ["ls -la"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


if __name__ == "__main__":
    run()
