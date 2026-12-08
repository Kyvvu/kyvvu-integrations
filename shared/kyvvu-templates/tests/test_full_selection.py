"""Review reproductions: security conditions must see the entire event."""
from pathlib import Path

import pytest
import yaml

from kyvvu_templates import BehaviorTemplate, limits

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = sorted([*ROOT.glob('harnesses/*/*/templates/*.template.yaml'),
                    *ROOT.glob('frameworks/*/*/templates/*.template.yaml')])


def claude():
    return BehaviorTemplate.from_path(ROOT / 'harnesses/kyvvu-claude/kyvvu_claude/templates/claude-code.template.yaml')


@pytest.mark.parametrize('path', TEMPLATES, ids=lambda p: p.stem)
def test_padding_before_routing_fields_does_not_change_classification(path):
    template = BehaviorTemplate.from_path(path)
    cases = yaml.safe_load((path.parents[2] / 'events/captured.yaml').read_text())['cases']
    case = next(c for c in cases if c['expected'] and c['expected']['kind'] in {'step.model', 'step.exec'})
    context = case['context']
    padded = {**{f'k{i}': 'x' * 100 for i in range(1000)}, **context}
    result = template.capture(padded, agent_id='a', task_id='t')
    small = template.capture(context, agent_id='a', task_id='t')
    assert (result.kind, result.verb, result.step_name) == (small.kind, small.verb, small.step_name)


def test_long_claude_command_is_classified():
    assert claude().match({'tool_name': 'Bash', 'tool_input': {'command': 'a' * 70000}})['kind'] == 'step.exec'


def test_secret_suffix_after_large_path_is_classified():
    for prefix in ('a', 'a' * 70000):
        result = claude().match({'tool_name': 'Read', 'tool_input': {'file_path': prefix + '.env'}})
        assert result['properties']['data']['classification'] == 'secret'


def test_full_conditions_see_long_string_and_collection():
    template = BehaviorTemplate({'format_version': 2, 'context': {
        'full': {'$expr': 'len(raw["text"]) == 70000 and len(raw["items"]) == 2000'},
    }, 'rules': [{'id': 'full', 'match': {'full': True}, 'behavior': {'kind': 'step.exec'}}]})
    assert template.match({'text': 'x' * 70000, 'items': list(range(2000))})['kind'] == 'step.exec'


def test_provenance_expansion_is_bounded_and_charged():
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec', 'input': {'$expr': 'raw'}},
    }]})
    context = {'k' * 16000: {str(i): 'x' * 1000 for i in range(500)}}
    with limits.event_budget() as budget:
        result = template.match(context)
    markers = result['properties']['template_truncation']
    assert len(markers) <= 32
    assert all(marker.get("path_clipped") for marker in markers)
    assert limits.data_size(markers) <= 16384
    assert all(sum(len(str(part)) for part in marker['path']) <= 256 for marker in markers)
    assert budget.operations > 0 and budget.allocations > 0
    limits.data_size(result)


def test_acs_host_at_end_of_large_command_is_preserved():
    template = BehaviorTemplate.from_path(ROOT / 'harnesses/kyvvu-acs/kyvvu_acs/templates/acs.template.yaml')
    for padding in ('', 'x' * 70000 + ' '):
        result = template.match({'method': 'steps/toolCallRequest', 'payload': {
            'tool': {'name': 'Bash'}, 'raw_command': padding + 'curl https://example.com/data',
        }})
        assert result['kind'] == 'step.exec'
        assert result['properties']['target']['host'] == 'example.com'


def test_acs_secret_suffix_after_large_path_is_classified():
    template = BehaviorTemplate.from_path(ROOT / 'harnesses/kyvvu-acs/kyvvu_acs/templates/acs.template.yaml')
    for padding in ('a', 'a' * 70000):
        result = template.match({'method': 'steps/toolCallRequest', 'payload': {
            'tool': {'name': 'Read'}, 'arguments': {'path': {'value': padding + '.env'}},
        }})
        assert result['properties']['data']['classification'] == 'secret'


def test_pathological_selection_raises_instead_of_changing_kind():
    template = BehaviorTemplate({'rules': [{
        'id': 'pathological', 'match': {'name_pattern': '(a+)+$'}, 'behavior': {'kind': 'step.exec'},
    }]})
    for size in (1000, 2000):
        with limits.event_budget() as budget, pytest.raises(limits.BudgetError):
            template.capture({'name': 'a' * size + '!'}, agent_id='a', task_id='t')
        assert budget.operations + budget.regex_steps + budget.allocations > budget.work_limit
        assert budget.work_limit == limits.MAX_REGEX_STEPS + limits.WORK_PER_BYTE * budget.input_size


def test_provenance_construction_spends_the_allocation_budget(monkeypatch):
    monkeypatch.setattr(limits, 'MAX_ALLOCATIONS', 128)
    monkeypatch.setattr(limits, 'ALLOCATION_PER_BYTE', 0)
    with limits.event_budget() as budget, pytest.raises(limits.BudgetError):
        BehaviorTemplate.copy_payload({'kind': 'step.exec'}, {
            'k' * 16000: {str(i): 'x' * 1000 for i in range(500)},
        })
    # Path construction is charged before its copies can expand provenance.
    assert budget.operations > 0


def test_clipped_provenance_path_does_not_disable_payload_depth_bound():
    nested = 'x' * 500_000
    for _ in range(25):
        nested = {'next': nested}
    result = BehaviorTemplate.copy_payload({'kind': 'step.exec'}, {'k' * 16000: nested})
    depth = 0
    item = result['input']['k' * 16000]
    while isinstance(item, dict) and 'next' in item:
        depth += 1
        item = item['next']
    assert depth < 16
    assert result['properties']['template_truncation']


def test_empty_values_do_not_make_repeated_traversal_free():
    template = BehaviorTemplate({'format_version': 2, 'context': {
        'history': {'$expr': 'raw["items"]'},
    }, 'rules': [{
        'id': 'model', 'match': {}, 'behavior': {
            'kind': 'step.model', 'input': {'$expr': '[len(history) for item in history]'},
        },
    }]})
    with pytest.raises(limits.BudgetError):
        template.match({'items': [''] * 5000})


def test_native_collection_views_charge_the_values_they_scan():
    template = BehaviorTemplate({'format_version': 2, 'context': {
        'keys': {'$expr': 'raw["mapping"].keys()'},
    }, 'rules': [{
        'id': 'model', 'match': {}, 'behavior': {
            'kind': 'step.model', 'input': {'$expr': '[min(keys) for item in raw["items"]]'},
        },
    }]})
    context = {'mapping': {'x' * 1000 + str(i): 1 for i in range(20)}, 'items': list(range(5000))}
    with pytest.raises(limits.BudgetError):
        template.match(context)


@pytest.mark.parametrize('path', TEMPLATES, ids=lambda p: p.stem)
def test_all_captured_classifications_survive_padding(path):
    template = BehaviorTemplate.from_path(path)
    cases = yaml.safe_load((path.parents[2] / 'events/captured.yaml').read_text())['cases']

    def classification(result):
        if result is None:
            return None
        data = (result.get('properties') or {}).get('data') or {}
        return result.get('kind'), result.get('verb'), data.get('classification')

    for case in cases:
        raw = case['context']
        large = {**{f'padding{i}': 'x' * 100 for i in range(1000)}, **raw}
        assert classification(template.match(raw)) == classification(template.match(large)), case['id']
