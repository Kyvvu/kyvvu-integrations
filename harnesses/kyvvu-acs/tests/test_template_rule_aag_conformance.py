# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Every ACS template rule maps a real hook to an AAG-conformant action.

``tests/events/rules/`` holds one ACS envelope per rule in the bundled
``acs.template.yaml``, named after the rule's ``id``. Each envelope is posted as
a real JSON-RPC hook to a real Guardian, and what the Guardian records is
checked twice:

* that the envelope reaches the rule it is named for — the Guardian runs with a
  ``--template`` overlay that copies every bundled rule, in order, with its
  ``step_name`` replaced by the rule id, so the recorded step names the rule
  that first-match-wins actually selected; and
* that, under the bundled template, every action the Guardian records validates
  against the pinned ``conformance/aag/action.schema.json`` through the shared
  checker the decorator integration and kyvvu-claude use.

A rule with no fixture fails the coverage test, so a new rule cannot ship
without one.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from conformance.aag import check_batches

from kyvvu_acs.acs import schemas
from kyvvu_acs.mapping import TEMPLATE_PATH
from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks

_RULE_FIXTURES = Path(__file__).resolve().parent / "events" / "rules"


def _template_rule_ids() -> list[str]:
    template = yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8"))
    return [str(rule["id"]) for rule in template["rules"]]


_RULE_IDS = _template_rule_ids()


def _fixture(rule_id: str) -> dict[str, Any]:
    envelope: dict[str, Any] = json.loads((_RULE_FIXTURES / f"{rule_id}.json").read_text(encoding="utf-8"))
    return envelope


def _covered_rule_ids() -> list[str]:
    """Rule ids that both exist in the template and have a fixture, for parametrisation."""
    return [rule_id for rule_id in _RULE_IDS if (_RULE_FIXTURES / f"{rule_id}.json").is_file()]


def _record(hooks: GuardianHooks, envelope: dict[str, Any]) -> list[dict[str, Any]]:
    """Open a session, post *envelope* as a hook, end the session; return the trace.

    The session is opened first so an ``agentTrigger`` lands in an open task as
    an ordinary step rather than opening one.
    """
    with hooks.client:
        hooks.post("steps/sessionStart", {})
        hooks.post(envelope["method"], envelope["params"]["payload"])
        return hooks.trace()


def _actions(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The AAG actions of a trace: sequenced entries, not the runner's violation records."""
    return [entry for entry in trace if "seq" in entry]


def _steps(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The behavioral steps of a trace, without its task boundaries."""
    return [step for step in _actions(trace) if not str(step["kind"]).startswith("task.")]


def _identity_overlay(path: Path) -> Path:
    """Write a ``--template`` overlay naming each bundled rule's step after its id.

    The copies keep the bundled order and match blocks, and the overlay is placed
    ahead of the bundled rules, so the copy that matches is the copy of the rule
    the bundled template would have selected.
    """
    template = yaml.safe_load(TEMPLATE_PATH.read_text(encoding="utf-8"))
    rules = []
    for rule in template["rules"]:
        tagged = copy.deepcopy(rule)
        tagged["id"] = f"identify_{rule['id']}"
        tagged["behavior"]["step_name"] = str(rule["id"])
        rules.append(tagged)
    path.write_text(yaml.safe_dump({"format_version": 2, "rules": rules}), encoding="utf-8")
    return path


def test_every_template_rule_has_a_mapping_fixture() -> None:
    """Each rule in acs.template.yaml has exactly one fixture named after its id."""
    fixtures = {path.stem for path in _RULE_FIXTURES.glob("*.json")}
    # Native approval is a synthetic transport context, not an ACS wire method.
    # Its replay and schema validation live in the factory capture contract.
    cases = yaml.safe_load((TEMPLATE_PATH.parents[2] / "events/captured.yaml").read_text())["cases"]
    internal = {case["rule"] for case in cases if case["event"] == "native_gate"}
    missing = [rule_id for rule_id in _RULE_IDS if rule_id not in fixtures | internal]
    stray = sorted(fixtures - set(_RULE_IDS))
    assert not missing, f"template rules with no mapping fixture in {_RULE_FIXTURES}: {missing}"
    assert not stray, f"mapping fixtures naming no template rule: {stray}"


@pytest.mark.parametrize("rule_id", _covered_rule_ids())
def test_rule_fixture_is_a_schema_valid_acs_envelope(rule_id: str) -> None:
    """The fixture is a request an ACS client could send: it validates against the ACS schemas."""
    envelope = _fixture(rule_id)
    method = envelope["method"]
    if method in schemas.supported_methods():
        assert schemas.validate(method, envelope) is None, f"{rule_id}.json is schema-invalid"
    else:
        assert method.startswith("protocols/MCP/"), f"{rule_id}.json uses unknown method {method}"


@pytest.mark.parametrize("rule_id", _covered_rule_ids())
def test_rule_fixture_reaches_the_template_rule_it_is_named_for(rule_id: str, tmp_path: Path) -> None:
    """Posted to the Guardian, the fixture is mapped by its own rule, not an earlier or later one."""
    hooks = GuardianHooks(
        ACS_GUARDIAN_MANIFEST, tmp_path / "logs",
        template_path=_identity_overlay(tmp_path / "identity.yaml"),
        trace_path=tmp_path / "trace.jsonl",
    )
    trace = _record(hooks, _fixture(rule_id))
    steps = (
        [step for step in _actions(trace) if step.get("kind") == "task.start"]
        if rule_id == "task_boundary" else _steps(trace)
    )
    assert [step["step_name"] for step in steps] == [rule_id], steps


@pytest.mark.parametrize("rule_id", _covered_rule_ids())
def test_rule_fixture_maps_to_actions_conforming_to_the_aag_action_schema(
    rule_id: str, tmp_path: Path,
) -> None:
    """Every action the Guardian records for the fixture validates against action.schema.json."""
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", trace_path=tmp_path / "trace.jsonl")
    trace = _actions(_record(hooks, _fixture(rule_id)))
    if rule_id == "task_boundary":
        assert len([step for step in trace if step.get("kind") == "task.start"]) == 1, trace
    else:
        assert len(_steps(trace)) == 1, trace
    batches = [
        {"agent_id": agent_id, "task_id": task_id, "steps": [
            {key: value for key, value in step.items() if key not in ("agent_id", "task_id")}
            for step in trace if (step["agent_id"], step["task_id"]) == (agent_id, task_id)
        ]}
        for agent_id, task_id in dict.fromkeys((step["agent_id"], step["task_id"]) for step in trace)
    ]
    check_batches(batches)
