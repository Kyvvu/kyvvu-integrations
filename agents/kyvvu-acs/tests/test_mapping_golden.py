"""Frozen outputs captured from the pre-refactor mapper and its existing suite.

Only generated action IDs and processing timestamps are excluded. Inputs,
outputs, properties, boundary metadata and trusted-name markers are compared.
"""
import json
from pathlib import Path

import pytest

from kyvvu_acs.mapping import mapper
from kyvvu_acs.acs.decider import Hook

CASES = json.loads((Path(__file__).parent / "fixtures" / "mapping-golden.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["function"])
def test_mapping_matches_original_output(case):
    arguments = dict(case["arguments"])
    arguments["hook"] = Hook(**arguments["hook"])
    behavior = getattr(mapper, case["function"])(**arguments)
    assert behavior.model_dump(mode="json", exclude={"timestamp", "action_id"}) == case["expected"]

    assert behavior._trusted_step_name == case["trusted_step_name"]


def test_guardian_task_start_uses_active_template(tmp_path):
    import yaml
    from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks

    overlay = tmp_path / "template.yaml"
    overlay.write_text(yaml.safe_dump({"format_version": 2, "rules": [{
        "id": "custom_start", "match": {"lifecycle": "open", "is_boundary": True},
        "behavior": {"kind": "task.start", "step_name": "task.start",
                     "properties": {"custom": "from-template"}},
    }]}))
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", template_path=overlay,
                          trace_path=tmp_path / "trace.jsonl")
    with hooks.client:
        hooks.post("steps/sessionStart", {})
        starts = [step for step in hooks.trace() if step.get("kind") == "task.start"]
    assert starts[0]["properties"]["custom"] == "from-template"



def test_overlay_rule_without_is_boundary_leaves_the_implicit_task_start_intact(tmp_path):
    """The first hook of a session is also its task.start; a tool-name rule must not take it."""
    import yaml
    from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks

    overlay = tmp_path / "template.yaml"
    overlay.write_text(yaml.safe_dump({"format_version": 2, "rules": [{
        "id": "budget_consume", "match": {"event": "toolCallRequest", "tool_name": "budget.consume"},
        "behavior": {"kind": "step.unknown", "step_name": "budget.consume",
                     "properties": {"budget": {"amount": {"$expr": "arguments.get('amount')"}}}},
    }]}))
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", template_path=overlay,
                          trace_path=tmp_path / "trace.jsonl")
    with hooks.client:
        decision = hooks.post("steps/toolCallRequest", {
            "tool": {"name": "budget.consume"}, "arguments": {"amount": {"value": 40}},
        })
        trace = hooks.trace()
    assert decision["decision"] == "allow"
    recorded = sorted((step for step in trace if step.get("seq") is not None), key=lambda step: step["seq"])
    assert [step["kind"] for step in recorded] == ["task.start", "step.unknown", "task.end"]
    assert recorded[1]["properties"]["budget"] == {"amount": 40}

@pytest.mark.parametrize('format_version', [1, 2])
def test_overlay_preserves_rule_format_and_colliding_id(format_version):
    literal = {'$expr': 'missing_name'} if format_version == 1 else {'$expr': "raw['payload']['value']"}
    protected_id = mapper.load_acs_template()._data['legacy_protected_rules'][0]
    template = mapper.merge_overlay_template({'format_version': format_version, 'rules': [{
        'id': protected_id, 'match': {'method': 'tools/call'}, 'behavior': {
            'kind': 'step.model', 'properties': {'literal': literal, 'items': [literal]},
        },
    }]})
    hook = Hook(**{**CASES[0]['arguments']['hook'], 'method': 'tools/call', 'payload': {'value': 7}})
    result = mapper.to_behavior(hook, template=template, task_id='t', seq=1)
    assert result.kind.value == 'step.model'
    assert result.properties['literal'] == (literal if format_version == 1 else 7)
    assert result.properties['items'] == ([literal] if format_version == 1 else [7])


def test_oversized_trigger_keeps_its_small_routing_fields():
    assert mapper.is_message_trigger({'text': 'a' * 1_100_000}) is False
    assert mapper.is_message_trigger({'trigger_type': 'user_message', 'text': 'a' * 1_100_000}) is True


def test_command_argument_after_large_filler_keeps_exec_kind():
    from kyvvu_acs.acs.decider import Hook
    from kyvvu_acs.mapping.mapper import to_behavior

    for count in (0, 1000):
        payload = {'tool': {'name': 'custom'}, 'arguments': {
            **{f'k{i}': {'value': 'x' * 100} for i in range(count)},
            'command': {'value': 'echo unsafe'},
        }}
        result = to_behavior(Hook('steps/toolCallRequest', 's', 'a', 'r',
                                  '2026-11-30T00:00:00+00:00', payload), task_id='t', seq=1)
        assert result.kind.value == 'step.exec'
