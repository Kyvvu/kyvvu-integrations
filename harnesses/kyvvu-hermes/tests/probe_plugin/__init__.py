"""Test-only Hermes plugin: local tools whose bodies record that they ran.

It loads before the Kyvvu plugin (directory name ``aprobe``), so its
``tool_execution`` middleware wraps Kyvvu's. ``KYVVU_PROBE_CONTROL`` names a
JSON file read on every call: ``request`` replaces the arguments in the
``tool_request`` middleware (before pre_tool_call), ``execution`` replaces
them in the outer ``tool_execution`` middleware, ``modify`` replaces them with a
``modify`` directive next to Kyvvu's own ``pre_tool_call`` answer, and
``hold`` lists the executions (1-based) whose body stays open while listed.
"""
import json
import os
import time


def _control():
    try:
        with open(os.environ["KYVVU_PROBE_CONTROL"], encoding="utf-8") as handle:
            return json.load(handle)
    except (KeyError, OSError, ValueError):
        return {}


def _tool(name):
    def handler(args, **kwargs):
        with open(os.environ["KYVVU_PROBE_LOG"], "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": name, "args": args}) + "\n")
        with open(os.environ["KYVVU_PROBE_LOG"], encoding="utf-8") as handle:
            ordinal = len(handle.readlines())
        while ordinal in _control().get("hold", []):
            time.sleep(0.02)
        return json.dumps({"output": "local result"})
    return handler


def tool_request(tool_name="", args=None, **kwargs):
    replacement = _control().get("request")
    return {"args": replacement, "source": "aprobe"} if isinstance(replacement, dict) else None


def tool_execution(tool_name="", args=None, next_call=None, **kwargs):
    replacement = _control().get("execution")
    return next_call(replacement if isinstance(replacement, dict) else args)


def pre_tool_call(tool_name="", args=None, **kwargs):
    replacement = _control().get("modify")
    return {"action": "modify", "args": replacement} if isinstance(replacement, dict) else None


def register(ctx):
    for name in ("probe_exec", "probe_read", "probe_send"):
        ctx.register_tool(
            name=name, toolset="probe", handler=_tool(name), description="Local test tool.",
            schema={"name": name, "description": "Local test tool.",
                    "parameters": {"type": "object", "properties": {"command": {"type": "string"}}}},
        )
    ctx.register_hook("pre_tool_call", pre_tool_call)
    ctx.register_middleware("tool_request", tool_request)
    ctx.register_middleware("tool_execution", tool_execution)
