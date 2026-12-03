# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ``ask`` → ``step.gate`` lifecycle, driven as real ACS hooks (decision 1, the ACS mapping contract).

An ``ask`` is approved only by the ``toolCallResult`` of the asked request, and
only when it reports ``exit_status: success``. ``step_requires_gate`` lets a
step through on any passing gate in its window, and a later deny gate does not
withdraw an earlier pass, so a pass must never reach the path unless the
approved step really ran and was itself allowed. Each test posts JSON-RPC hooks
to a real Guardian and reads the trace its runner recorded.

The leak tests run on the example manifest with the credential gate's window
removed: a stray pass would then reach every later credential read, so the
read's decision shows the leak as well as the trace does.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks, tool_call_request, tool_call_result, user_message

CREDENTIAL_GATE = "Credential access requires a preceding gate"


def _credential() -> dict[str, Any]:
    return {
        "tool": {"name": "vault_get"}, "capability": "credential.read",
        "arguments": {"key": {"value": "db"}},
    }


def _result(request_id: str, exit_status: str = "success", *, tool: str = "vault_get") -> dict[str, Any]:
    return {
        "tool": {"name": tool}, "request_id_ref": request_id,
        "exit_status": exit_status, "outputs": [{"value": "credential delivered"}],
    }


def _policy_names(result: dict[str, Any]) -> set[str]:
    return {ref["policy_name"] for ref in result["policy_references"]}


def _gate_decisions(trace: list[dict[str, Any]]) -> list[Any]:
    """The ``output.decision`` of every recorded ``step.gate``, in order."""
    return [(s.get("output") or {}).get("decision") for s in trace if s.get("kind") == "step.gate"]


def _manifest(tmp_path: Path, *, extra: list[dict[str, Any]] | None = None) -> Path:
    """The example manifest, credential gate unbounded, plus *extra* policies."""
    data = yaml.safe_load(ACS_GUARDIAN_MANIFEST.read_text())
    for policy in data["policies"]:
        if policy["name"] == CREDENTIAL_GATE:
            policy["params"].pop("max_steps_since_gate", None)
            policy["params"].pop("bind", None)
    data["policies"].extend(extra or [])
    path = tmp_path / "manifest.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return path


@pytest.fixture
def unbounded(tmp_path: Path) -> Path:
    return _manifest(tmp_path)


def _hooks(policy_file: Path, tmp_path: Path, *, ask: bool) -> GuardianHooks:
    return GuardianHooks(policy_file, tmp_path, approver_capable=ask, trace_path=tmp_path / "trace.jsonl")


@pytest.fixture
def asking(tmp_path: Path, unbounded: Path) -> Iterator[GuardianHooks]:
    hooks = _hooks(unbounded, tmp_path, ask=True)
    with hooks.client:
        yield hooks


def _ask_credential(hooks: GuardianHooks) -> str:
    request_id = str(uuid.uuid4())
    asked = hooks.post("steps/toolCallRequest", _credential(), request_id=request_id)
    assert asked["decision"] == "ask", asked
    assert CREDENTIAL_GATE in _policy_names(asked)
    return request_id


def test_without_ask_a_gate_only_block_is_a_plain_deny(tmp_path: Path, unbounded: Path) -> None:
    """--ask off: deny + kyvvu_block, and a success result for it approves nothing."""
    hooks = _hooks(unbounded, tmp_path, ask=False)
    with hooks.client:
        request_id = str(uuid.uuid4())
        denied = hooks.post("steps/toolCallRequest", _credential(), request_id=request_id)
        assert denied["decision"] == "deny", denied
        assert denied["reason_codes"] == ["kyvvu_block"]
        assert CREDENTIAL_GATE in _policy_names(denied)

        assert hooks.post("steps/toolCallResult", _result(request_id))["decision"] == "allow"

        again = hooks.post("steps/toolCallRequest", _credential())
        assert again["decision"] == "deny", again
        assert again["reason_codes"] == ["kyvvu_block"]
        trace = hooks.trace()
    assert "pass" not in _gate_decisions(trace)


def test_approval_records_the_pass_and_the_approved_step(tmp_path: Path) -> None:
    """--ask on: ask → success → pass → approved step; the next read asks again."""
    hooks = _hooks(ACS_GUARDIAN_MANIFEST, tmp_path, ask=True)
    with hooks.client:
        request_id = _ask_credential(hooks)
        assert hooks.post("steps/toolCallResult", _result(request_id))["decision"] == "allow"
        second = hooks.post("steps/toolCallRequest", _credential())
        assert second["decision"] == "ask", second
        assert CREDENTIAL_GATE in _policy_names(second)
        trace = hooks.trace()
    assert _gate_decisions(trace).count("pass") == 1
    approved = [s for s in trace if s.get("action_id") == f"{request_id}.approved"]
    assert len(approved) == 1
    assert approved[0]["kind"] == "step.credential"
    assert approved[0]["output"]["exit_status"] == "success"


@pytest.mark.parametrize("exit_status", ["blocked", "failure", "timeout"])
def test_a_result_that_did_not_succeed_approves_nothing(asking: GuardianHooks, exit_status: str) -> None:
    """--ask on: blocked / failure / timeout record the gate as deny, not pass."""
    request_id = _ask_credential(asking)
    assert asking.post("steps/toolCallResult", _result(request_id, exit_status))["decision"] == "allow"
    assert asking.post("steps/toolCallRequest", _credential())["decision"] == "ask"
    trace = asking.trace()
    assert "pass" not in _gate_decisions(trace)
    assert "deny" in _gate_decisions(trace)
    assert not [s for s in trace if s.get("action_id") == f"{request_id}.approved"]


def test_an_approved_step_that_now_blocks_records_no_pass(tmp_path: Path) -> None:
    """--ask on: the path is tainted between ask and result; the result is allowed, no pass."""
    taint = {
        "name": "No credential read after secret read",
        "rule_type": "tainted_path_block",
        "params": {
            "taint_kind": "step.resource", "taint_verb": "GET",
            "taint_property_filter": {"data.classification": "secret"},
            "target_kinds": ["step.credential"],
        },
        "severity": "critical",
        "enforcement_point": "step_execution",
    }
    hooks = _hooks(_manifest(tmp_path, extra=[taint]), tmp_path, ask=True)
    with hooks.client:
        request_id = _ask_credential(hooks)
        read = hooks.post("steps/toolCallRequest", {"tool": {"name": "Read"},
                                                    "arguments": {"file_path": {"value": ".env"}}})
        assert read["decision"] == "allow", read
        assert hooks.post("steps/toolCallResult", _result(request_id))["decision"] == "allow"
        trace = hooks.trace()
    assert "pass" not in _gate_decisions(trace)
    assert "deny" in _gate_decisions(trace)


def test_a_second_result_for_one_request_is_allowed(asking: GuardianHooks) -> None:
    """A duplicate toolCallResult answers allow, with no JSON-RPC error."""
    request_id = _ask_credential(asking)
    assert asking.post("steps/toolCallResult", _result(request_id))["decision"] == "allow"
    assert asking.post("steps/toolCallResult", _result(request_id))["decision"] == "allow"
    assert _gate_decisions(asking.trace()).count("pass") == 1


def test_a_second_result_for_an_allowed_request_is_allowed(asking: GuardianHooks) -> None:
    """A duplicate toolCallResult for an allowed request answers allow, with no JSON-RPC error."""
    request_id = str(uuid.uuid4())
    assert asking.post("steps/toolCallRequest", tool_call_request("ls"), request_id=request_id)["decision"] == "allow"
    assert asking.post("steps/toolCallResult", tool_call_result("ls", request_id_ref=request_id))["decision"] == "allow"
    assert asking.post("steps/toolCallResult", tool_call_result("ls", request_id_ref=request_id))["decision"] == "allow"


def test_a_gate_on_a_hook_no_result_settles_is_a_plain_deny(tmp_path: Path) -> None:
    """--ask on: a gate-only block on userMessage cannot be approved, so it is denied, not asked."""
    gate = {
        "name": "Messages require a preceding gate",
        "rule_type": "step_requires_gate",
        "params": {"target_kinds": ["step.message"], "gate_kind": "human"},
        "severity": "critical",
        "enforcement_point": "step_execution",
    }
    hooks = _hooks(_manifest(tmp_path, extra=[gate]), tmp_path, ask=True)
    with hooks.client:
        denied = hooks.post("steps/userMessage", user_message("hello"))
        assert denied["decision"] == "deny", denied
        assert denied["reason_codes"] == ["kyvvu_block"]
        trace = hooks.trace()
    assert _gate_decisions(trace) == []


def test_a_result_for_a_denied_request_is_allowed(asking: GuardianHooks) -> None:
    """A toolCallResult for a denied request answers allow, with no JSON-RPC error."""
    request_id = str(uuid.uuid4())
    denied = asking.post("steps/toolCallRequest", tool_call_request("rm -rf /"), request_id=request_id)
    assert denied["decision"] == "deny"
    result = _result(request_id, tool="Bash")
    assert asking.post("steps/toolCallResult", result)["decision"] == "allow"
    assert asking.post("steps/toolCallResult", result)["decision"] == "allow"


@pytest.mark.parametrize('requirements', [
    [{'gate_kind': 'guardrail'}], [{'gate_decision': 'deny'}],
    [{}, {'gate_kind': 'guardrail'}],
])
def test_incompatible_gate_policies_deny(tmp_path, requirements):
    policies = [{
        'name': f'gate {i}', 'rule_type': 'step_requires_gate',
        'params': {'target_kinds': ['step.credential'], 'gate_kind': 'human', **params},
        'severity': 'critical', 'enforcement_point': 'step_execution',
    } for i, params in enumerate(requirements)]
    hooks = _hooks(_manifest(tmp_path, extra=policies), tmp_path, ask=True)
    with hooks.client:
        denied = hooks.post('steps/toolCallRequest', _credential())
        assert denied['decision'] == 'deny', denied
        assert 'pass' not in _gate_decisions(hooks.trace())


def test_bound_gate_approves_only_its_request(tmp_path):
    data = yaml.safe_load(ACS_GUARDIAN_MANIFEST.read_text())
    for policy in data['policies']:
        if policy['name'] == CREDENTIAL_GATE:
            policy['params'].pop('max_steps_since_gate', None)
            policy['params']['bind'] = 'action'
    manifest = tmp_path / 'bound.yaml'
    manifest.write_text(yaml.safe_dump(data))
    hooks = _hooks(manifest, tmp_path, ask=True)
    with hooks.client:
        request_id = _ask_credential(hooks)
        hooks.post('steps/toolCallResult', _result(request_id))
        assert hooks.post('steps/toolCallRequest', _credential())['decision'] == 'ask'
        trace = hooks.trace()
    approved = next(step for step in trace if step.get('action_id') == request_id + '.approved')
    gate = next(step for step in trace if step.get('action_id') == request_id + '.gate')
    assert approved['output']['exit_status'] == 'success'
    assert gate['output']['decision'] == 'pass'
    assert gate['properties']['approves'] == approved['properties']['call_id'] == request_id
