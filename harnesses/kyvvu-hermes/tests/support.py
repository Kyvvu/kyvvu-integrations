"""Shared helpers: a real engine runner and the real sidecar service, offline."""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
from unittest.mock import patch

from kyvvu_engine import Behavior, KyvvuRunner, KyvvuSettings, load_manifest_policies

from kyvvu_hermes import bundled_manifest_path, mapper
from kyvvu_hermes.config import Config
from kyvvu_hermes.serve_events import Service

GATE_POLICY: dict[str, Any] = {
    "name": "Approve terminal commands", "rule_type": "step_requires_gate",
    "params": {"target_kinds": ["step.exec"], "gate_kind": "human", "bind": "action"},
    "severity": "critical", "enforcement_point": "step_execution",
}
OVERSIZE = 300_000


TEST_POLICIES = list(load_manifest_policies(str(Path(__file__).parent / "manifests" / "test.yaml")))


def bundled_policies() -> list[dict[str, Any]]:
    return list(load_manifest_policies(str(bundled_manifest_path())))


def local_runner(policies: list[dict[str, Any]], **settings: Any) -> KyvvuRunner:
    return KyvvuRunner(settings=KyvvuSettings(
        api_key="", api_url="", policies=policies, policy_file="", log_location="none",
        incident_location="none", sweep_enabled=False, **settings,
    ))


class Recording:
    """The service on a real local runner, keeping every action the engine received."""

    def __init__(self, policies: list[dict[str, Any]] | None = None, **config: Any) -> None:
        self.runner = local_runner(TEST_POLICIES if policies is None else policies)
        self.evaluated: list[Behavior] = []
        self.recorded: list[Behavior] = []
        evaluate, record = self.runner.evaluate, self.runner.record

        def observe(behavior: Behavior, context: Any = None) -> Any:
            self.evaluated.append(behavior)
            return evaluate(behavior, context)

        def completed(behavior: Behavior, context: Any = None) -> Any:
            self.recorded.append(behavior)
            return record(behavior, context)

        self.runner.evaluate = observe  # type: ignore[method-assign]
        self.runner.record = completed  # type: ignore[method-assign]
        self.service = Service(self.runner, Config(
            api_key="", agent_key="offline-contract", environment="development", **config,
        ))

    def send(self, event: str, approval: bool = True, **data: Any) -> dict[str, Any]:
        body: dict[str, Any] = {"event": event, "data": data}
        if event == "pre_tool_call":
            body["approval"] = {"available": approval, "reason": "" if approval else "nobody can be asked"}
        return self.service.handle(body)

    def close(self) -> None:
        self.runner.stop()


def tool_call(tool_name: str, args: dict[str, Any], call: str = "call-1", **extra: Any) -> dict[str, Any]:
    return {"tool_name": tool_name, "args": args, "session_id": "contract-session", "task_id": "contract",
            "tool_call_id": call, "turn_id": "turn-1", "api_request_id": "request-1", **extra}


def replay(case: dict[str, Any], template_path: Path) -> list[Behavior]:
    """Drive the sidecar's event entry point with a captured input and return its actions."""
    spec = copy.deepcopy(case["input"])
    policies = [GATE_POLICY] if spec.get("gate") else []
    with patch.object(mapper, "_TEMPLATE_PATH", template_path), patch.object(mapper, "_TEMPLATE_CACHE", {}):
        recording = Recording(policies)
        try:
            for body in spec["events"]:
                if spec.get("oversize") and body["event"] == "pre_tool_call":
                    body["data"]["args"][spec["oversize"]] = "x" * OVERSIZE
                recording.service.handle(body)
            return [*recording.recorded, *recording.evaluated]
        finally:
            recording.close()


def regex_policy(name: str, pattern: str, severity: str = "critical") -> dict[str, Any]:
    return {"name": name, "rule_type": "not", "severity": severity, "enforcement_point": "step_execution",
            "params": {"condition": {"rule_type": "field_matches_regex",
                                     "params": {"field": "properties.command", "pattern": pattern}}}}


BLOCK_POLICY = regex_policy("No forbidden command", "forbidden")
WARN_POLICY = regex_policy("Careful with risky commands", "risky", "high")
