"""Oversized capture retains the rule's policy meaning."""
from pathlib import Path

import pytest
import yaml

from kyvvu_templates import BehaviorTemplate, limits

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = sorted([*ROOT.glob('harnesses/*/*/templates/*.template.yaml'),
                    *ROOT.glob('frameworks/*/*/templates/*.template.yaml')])


@pytest.mark.parametrize('path', TEMPLATES, ids=lambda p: p.stem)
def test_packaged_templates_keep_kind_with_large_payload(path):
    template = BehaviorTemplate.from_path(path)
    package = path.parents[2]
    cases = yaml.safe_load((package / 'events/captured.yaml').read_text())['cases']
    cases = [case for case in cases if case['expected'] and case['expected']['kind'] in {'step.model', 'step.exec'}]
    assert cases
    for case in cases[:1]:
        context = case['context']
        # Enlarge actual captured payload leaves, keeping routing identifiers.
        def enlarge(value, key=''):
            if isinstance(value, dict):
                return {k: enlarge(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [enlarge(v, key) for v in value]
            if isinstance(value, str) and key in {'content', 'prompt', 'text', 'command', 'input', 'input_str', 'query', 'code', 'value'}:
                return value + ' ' + 'x' * 1_048_576
            return value
        large = enlarge(context)
        if large == context:
            large = {**context, 'messages': [{'role': 'user', 'content': 'x' * 1_048_576}]}
        result = template.match(large)
        assert result is not None
        for field in ('kind', 'verb', 'step_name'):
            assert result.get(field) == case['expected'].get(field)
        # Only copied fields need a truncation marker.
        limits.data_size(result)


@pytest.mark.parametrize('version', [1, 2])
def test_large_payload_marked_and_small_sibling_preserved(version):
    template = BehaviorTemplate({'format_version': version, 'rules': [{
        'id': 'tool', 'match': {'event': 'tool', 'tool.name': 'execute'},
        'behavior': {'kind': 'step.exec', 'step_name': '{{ tool.name }}',
                     'input': {'$expr': 'raw["payload"]'} if version == 2 else '{{ payload }}'},
    }]})
    result = template.match({'payload': 'x' * 1_048_576, 'event': 'tool', 'tool': {'name': 'execute'}})
    assert result['kind'] == 'step.exec'
    assert result['step_name'] == 'execute'
    assert result['properties']['template_truncation'][0] == {
        'path': ['input'], 'original_size': 1_048_576, 'unit': 'characters',
    }
    limits.data_size(result)


def test_selection_budget_exhaustion_raises_in_match_and_capture(monkeypatch):
    template = BehaviorTemplate({'rules': [{'id': 'all', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
    monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    for operation in (template.match, template.capture, template.prepare_context):
        with pytest.raises(limits.BudgetError):
            operation({'event': 'tool'})


def test_large_history_is_fully_available_before_copying():
    template = BehaviorTemplate({'format_version': 2, 'context': {
        'full': {'$expr': 'len(raw["messages"]) == 2000'},
    }, 'rules': [{
        'id': 'model', 'match': {'full': True},
        'behavior': {'kind': 'step.model', 'input': {'$expr': 'raw["messages"]'}},
    }]})
    result = template.match({'messages': [{'content': 'x' * 1024}] * 2000})
    assert result['kind'] == 'step.model'
    assert result['properties']['template_truncation']
    limits.data_size(result)


def test_large_string_conditions_use_full_value():
    template = BehaviorTemplate({'format_version': 2, 'context': {
        'full': {'$expr': 'len(raw["payload"]) == 1048576'},
    }, 'rules': [{
        'id': 'exec', 'match': {'full': True},
        'behavior': {'kind': 'step.exec', 'input': {'$expr': 'raw["payload"]'}},
    }]})
    result = template.match({'payload': 'x' * 1_048_576})
    assert result['kind'] == 'step.exec'
    assert len(result['input']) <= 16_384


def test_copied_payload_limits_preserve_identity_and_existing_metadata():
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'exec', 'match': {}, 'behavior': {
            'kind': 'step.resource', 'verb': 'POST', 'step_name': 'execute',
            'input': {'$expr': 'raw["payload"]'}, 'output': {'$expr': 'raw["payload"]'},
            'properties': {'$expr': 'raw["payload"]'}, 'meta': {'transport': 'test'},
        },
    }]})
    result = template.capture({'payload': {'argument': 'x' * 1_048_576}}, agent_id='a', task_id='t')
    assert result.kind.value == 'step.resource'
    assert result.verb == 'POST'
    assert result.step_name == 'execute'
    assert result.meta['transport'] == 'test'
    assert result.properties['template_truncation'][0]['original_size'] == 1_048_576
    assert len(result.input['argument']) < 1_048_576


def test_full_command_cannot_look_like_a_complete_directory_listing():
    template = BehaviorTemplate.from_path(
        ROOT / 'harnesses/kyvvu-acs/kyvvu_acs/templates/acs.template.yaml',
    )
    result = template.match({'method': 'steps/toolCallRequest', 'payload': {
        'tool': {'name': 'Bash'}, 'raw_command': 'ls' + 'a' * 70000 + '; echo unsafe',
    }})
    assert result['kind'] == 'step.exec'


def test_aggregate_copied_output_is_truncated_after_rule_selection():
    template = BehaviorTemplate({'rules': [{
        'id': 'exec', 'match': {}, 'behavior': {
            'kind': 'step.exec', 'step_name': 'execute',
            'properties': {key: 'x' * 100_000 for key in ('a', 'b', 'c')},
        },
    }]})
    result = template.match({})
    assert result['kind'] == 'step.exec'
    assert result['step_name'] == 'execute'
    assert result['properties']['template_truncation'][0] == {
        'path': ['properties', 'a'], 'original_size': 100_000, 'unit': 'characters',
    }
    limits.data_size(result)


def test_cyclic_payload_is_denied_before_selection():
    payload = {}
    payload['again'] = payload
    template = BehaviorTemplate({'rules': [{'id': 'all', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
    with pytest.raises(limits.BudgetError, match='cycle'):
        template.match({'payload': payload})


def test_oversized_unused_key_does_not_change_selection():
    template = BehaviorTemplate({'rules': [{'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
    assert template.match({'x' * 1_048_576: 'value'})['kind'] == 'step.exec'


def test_oversize_mapping_uses_deterministic_counted_work():
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'exec', 'match': {'event': 'tool'}, 'behavior': {
            'kind': 'step.exec', 'input': {'$expr': 'raw["arguments"]'},
        },
    }]})
    context = {'event': 'tool', 'arguments': {'value': 'x' * 1_048_576}}
    runs = []
    for _ in range(2):
        with limits.event_budget() as budget:
            result = template.match(context)
        runs.append((result, budget.operations, budget.iterations, budget.allocations, budget.regex_steps))
    assert runs[0] == runs[1]
    assert runs[0][1] > 0
