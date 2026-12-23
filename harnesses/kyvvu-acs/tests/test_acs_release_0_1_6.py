# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The two additions of ACS release 0.1.6 that reach a Guardian."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks, tool_call_request


def test_session_end_with_decision_failures_gets_a_decision(tmp_path: Path) -> None:
    """A sessionEnd whose summary counts decision failures per class is accepted."""
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs")
    with hooks.client:
        hooks.post("steps/sessionStart", {"source": "startup"})
        result = hooks.post("steps/sessionEnd", {
            "reason": "completed",
            "summary": {"outcome": "ok", "decision_failures": {"timeout": 1, "unreachable": 0}},
        })
    assert result["decision"] == "allow", result


def test_unresolved_request_id_ref_is_kept_in_the_record(tmp_path: Path) -> None:
    """A toolCallResult whose request_id_ref names no earlier request is recorded with the reference."""
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", trace_path=tmp_path / "trace.jsonl")
    unknown = str(uuid.uuid4())
    result_id = str(uuid.uuid4())
    with hooks.client:
        hooks.post("steps/sessionStart", {"source": "startup"})
        assert hooks.post("steps/toolCallRequest", tool_call_request("ls -la"))["decision"] == "allow"
        result = hooks.post("steps/toolCallResult", {
            "tool": {"name": "Bash"}, "exit_status": "success",
            "outputs": [{"value": "x"}], "request_id_ref": unknown,
        }, request_id=result_id)
        trace = hooks.trace()
    assert result["decision"] == "allow", result
    recorded = [step for step in trace if step.get("action_id") == result_id]
    assert len(recorded) == 1, trace
    assert recorded[0]["input"]["request_id_ref"] == unknown, json.dumps(recorded[0])
