"""Replay the engine's pinned policy cases through a real Hermes Agent.

The driver sends every case action as a tool call through Hermes' dispatcher
with the Kyvvu plugin loaded. The sidecar runs in a worker process on the
engine runner the shared ``Replay`` instruments, so the evidence holds what
the engine received, decided and exported. Only the clock and the action
identity are taken from the case; no decision is substituted.
"""
from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from typing import IO, Any

import yaml

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.conformance import ConformanceEvidence, Observation

SESSION = "conformance-session"


def applicability(steps: list[dict[str, Any]]) -> str | None:
    if any("registration" in step for step in steps):
        return "Hermes hooks do not carry platform registrations."
    kinds = {step["action"]["kind"] for step in steps if "action" in step}
    if "step.model" in kinds:
        return "Hermes reports model calls after the provider answered; no hook can stop one."
    if "step.gate" in kinds:
        return "Gates are recorded from Hermes' approval prompt, not from an independent AAG gate sequence."
    if any(kind.startswith("task.") for kind in kinds):
        return "Task boundaries come from Hermes' session hooks, not from a tool call."
    return None


def _receive(stream: IO[str]) -> dict[str, Any]:
    if not select.select([stream], [], [], 60)[0]:
        raise TimeoutError("the conformance worker did not answer")
    line = stream.readline()
    if not line:
        raise RuntimeError("the conformance worker exited without evidence")
    answer: dict[str, Any] = json.loads(line)
    return answer


def conformance(path: Path) -> ConformanceEvidence:
    from tests.conftest import Host
    from tests.hermes_env import resolve_hermes_python

    steps = read_yaml(path)["action_sequence"]
    reason = applicability(steps)
    if reason:
        return ConformanceEvidence([], [], [], not_applicable=reason)
    with tempfile.TemporaryDirectory(prefix="kc", dir="/tmp") as directory:
        host = Host(Path(directory), resolve_hermes_python())
        host.setup([])
        worker = subprocess.Popen(
            [sys.executable, __file__, str(path), str(host.kyvvu)], env=host.env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=Path(__file__).parents[1],
        )
        try:
            assert worker.stdin is not None and worker.stdout is not None
            _receive(worker.stdout)
            assert "kyvvu" in host.start()
            bodies: set[int] = set()
            held: list[int] = []
            for index, step in enumerate(steps):
                worker.stdin.write(json.dumps({"prepare": index}) + "\n")
                worker.stdin.flush()
                _receive(worker.stdout)
                if "end_task" in step:
                    continue
                before = len(host.executed())
                call = {"tool": "probe_exec", "args": step["action"].get("input", {}), "call": f"case-{index}",
                        "session": SESSION}
                if step.get("pending"):
                    held.append(before + 1)
                    host.control.write_text(json.dumps({"hold": held}))
                    host.send(op="start", **call)
                    deadline = time.monotonic() + 20
                    while len(host.executed()) == before and time.monotonic() < deadline:
                        time.sleep(0.05)
                else:
                    host.send(op="call", **call)
                if len(host.executed()) > before:
                    bodies.add(index)
            worker.stdin.write('{"finish": true}\n')
            worker.stdin.flush()
            result = _receive(worker.stdout)
            host.control.write_text("{}")
            host.send(op="join")
        finally:
            worker.terminate()
            worker.wait(timeout=20)
            host.close()
    evidence = ConformanceEvidence(
        [Observation(**item) for item in result["observations"]], result["exported"], result["platform_callers"],
    )
    expected = [index for index, step in enumerate(steps) if "action" in step]
    if len(evidence.observations) != len(expected):
        raise AssertionError(f"Hermes did not submit every case action: {result['observations']}")
    return replace(evidence, observations=[
        replace(item, body_executed=index in bodies)
        for item, index in zip(evidence.observations, expected, strict=True)
    ])


def worker() -> None:
    """Host the sidecar application on the instrumented runner."""
    import secrets
    import threading
    from unittest.mock import patch

    import uvicorn
    from kyvvu_templates import BehaviorTemplate

    from kyvvu_integration_tests.host_conformance import Replay, action_fields
    from kyvvu_hermes import config as config_mod
    from kyvvu_hermes import serve_events, serve_process

    source, directory = Path(sys.argv[1]), Path(sys.argv[2])
    replay = Replay(source, runner_only=True)
    capture = BehaviorTemplate.capture

    def frozen(template: Any, context: dict[str, Any], **envelope: Any) -> Any:
        action = replay.current.get("action", {})
        if action and context.get("event") == "pre_tool_call":
            envelope["timestamp"] = datetime.fromisoformat(action["timestamp"].replace("Z", "+00:00"))
            envelope["action_id"] = action["action_id"]
        return capture(template, context, **envelope)

    replay.stack.enter_context(patch.object(BehaviorTemplate, "capture", frozen))
    template = directory / "scenario.template.yaml"
    template.write_text(yaml.safe_dump({"name": "scenario", "format_version": 2, "rules": [
        {"id": f"case_{index}", "match": {"tool_call_id": f"case-{index}"}, "behavior": action_fields(step["action"])}
        for index, step in enumerate(replay.case["action_sequence"]) if "action" in step
    ]}, sort_keys=False))
    saved = config_mod.load(directory)
    config_mod.save(replace(saved, template_file=str(template), agent_id="agent"), directory)
    token = secrets.token_urlsafe(32)
    config_mod.secure_write(serve_process.token_path(directory), token + "\n")
    app = replay.runner.create_app(token=token, policies=[], api_key="", api_url="", log_location="none")
    app.state.kyvvu_runner.stop()
    app.state.kyvvu_runner = replay.runner
    os.environ["KYVVU_HERMES_CONFIG_DIR"] = str(directory)
    serve_events.install(app)
    service = app.state.kyvvu_hermes
    context = service._context
    service._context = lambda task_id: {
        **context(task_id), **replay.case.get("context", {}), **replay.current.get("context", {}),
    }
    server = uvicorn.Server(uvicorn.Config(app, uds=str(serve_process.socket_path(directory)), log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("the sidecar application failed to start")
        time.sleep(0.01)
    print(json.dumps({"ready": True}), flush=True)
    tasks: dict[str, Any] = {}
    try:
        for line in sys.stdin:
            command = json.loads(line)
            if command.get("finish"):
                print(json.dumps(asdict(replay.finish())), flush=True)
                break
            step = replay.case["action_sequence"][command["prepare"]]
            replay.current = step
            if "end_task" in step:
                replay.runner.end_task(step["end_task"], "agent")
            else:
                task_id = step["action"]["task_id"]
                if not replay.runner.is_task_open(task_id):
                    replay.runner.restore_task(task_id, "agent")
                service.sessions[SESSION] = tasks.setdefault(task_id, serve_events.Session(task_id=task_id))
            print(json.dumps({"prepared": True}), flush=True)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        replay.stack.close()


if __name__ == "__main__":
    worker()
