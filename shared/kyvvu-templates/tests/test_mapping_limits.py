"""Hostile templates and captured data stay bounded at the public boundary."""
import pytest

from kyvvu_templates import BehaviorTemplate, TemplateError, limits


def mapping(expression):
    return BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'value', 'match': {}, 'behavior': {
            'kind': 'step.unknown', 'properties': {'value': {'$expr': expression}},
        },
    }]})


@pytest.mark.parametrize('expression', [
    '[a for a in raw["items"] for b in raw["items"] for c in raw["items"]]',
    '[[[c for c in raw["items"]] for b in raw["items"]] for a in raw["items"]]',
    'raw["text"].replace("", raw["text"] )',
    'sub("", raw["text"], raw["text"])',
])
def test_budget_breach_raises_with_warning(expression, caplog, monkeypatch):
    monkeypatch.setattr(limits, "WORK_PER_BYTE", 0)
    monkeypatch.setattr(limits, "MAX_REGEX_STEPS", 50000)
    monkeypatch.setattr(limits, "MAX_ALLOCATIONS", 262144)
    tpl = mapping(expression)
    with pytest.raises(limits.BudgetError):
        tpl.capture({'items': list(range(30)), 'text': 'a' * 2000}, agent_id='a', task_id='t', seq=1)
    assert 'budget' in caplog.text.lower()
    # The next event has a fresh budget.
    assert mapping('1').match({})['properties']['value'] == 1


@pytest.mark.parametrize('expression,expected', [
    ("search('(a+)+$', raw['text'])", None),
    ("fullmatch('(a+)+$', raw['text'])", False),
    ("split('(a+)+$', raw['text'])", None),
    ("sub('(a+)+$', 'x', raw['text'])", None),
])
@pytest.mark.timeout(30)
def test_regex_is_bounded(expression, expected, caplog):
    tpl = mapping(expression)
    if expected is None:
        with limits.event_budget() as budget, pytest.raises(limits.BudgetError):
            tpl.match({'text': 'a' * 10000 + '!'})
        assert budget.regex_steps > limits.MAX_REGEX_STEPS
        assert 'budget' in caplog.text.lower()
    else:
        with limits.event_budget() as budget:
            result = tpl.match({'text': 'a' * 10000 + '!'})
        # Memoization proves the anchored mismatch within the work allowance.
        assert budget.regex_steps <= limits.MAX_REGEX_STEPS
        assert result['properties']['value'] is expected


@pytest.mark.timeout(30)
def test_original_regex_probe_completes():
    assert mapping("search('(a+)+$', raw['text'])").match({'text': 'a' * 26 + '!'})['properties']['value'] == ''


@pytest.mark.parametrize('expression', [' + '.join(['1'] * 600), 'not ' * 70 + 'True', repr('x' * 20000)])
def test_expression_complexity_rejected_at_load(expression):
    with pytest.raises(TemplateError, match='budget'):
        mapping(expression)


@pytest.mark.parametrize('format_version', [1, 2])
def test_cyclic_yaml_rejected_at_load(tmp_path, format_version):
    path = tmp_path / 'cycle.yaml'
    path.write_text(f'format_version: {format_version}\nrules: []\ncycle: &cycle [*cycle]\n')
    with pytest.raises(TemplateError, match='cycle'):
        BehaviorTemplate.from_path(path)


def test_template_size_rejected_before_yaml_parse(tmp_path):
    path = tmp_path / 'large.yaml'
    path.write_text('#' + 'x' * 1_100_000)
    with pytest.raises(TemplateError, match='budget'):
        BehaviorTemplate.from_path(path)


def test_large_event_is_copied_with_truncation_but_excessive_depth_denies():
    result = mapping('raw').match({'value': 'x' * 1_100_000})
    assert result['properties']['template_truncation']
    limits.data_size(result)
    with pytest.raises(limits.BudgetError, match='depth'):
        mapping('raw').match({'value': nested_data(150)})


def nested_data(depth):
    result = {}
    for _ in range(depth):
        result = {'nested': result}
    return result


@pytest.mark.parametrize('format_version', [1, 2])
def test_list_rendering_respects_source_format(format_version):
    tpl = BehaviorTemplate({'format_version': format_version, 'rules': [{
        'id': 'value', 'match': {}, 'behavior': {'kind': 'step.unknown', 'properties': {
            'items': [{'nested': [{'$expr': "raw['value']"}, '{{ value }}']}],
        }},
    }]})
    expected = [7, '7'] if format_version == 2 else [{'$expr': "raw['value']"}, '{{ value }}']
    assert tpl.match({'value': 7})['properties']['items'] == [{'nested': expected}]


def test_total_iterations_are_shared_across_context_and_finalization(caplog, monkeypatch):
    monkeypatch.setattr(limits, "WORK_PER_BYTE", 0)
    values = {f'value{i}': {'$expr': '[x for x in raw["items"]]'} for i in range(25)}
    tpl = BehaviorTemplate({'format_version': 2, 'context': values, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {'kind': 'step.model'},
    }]})
    with pytest.raises(limits.BudgetError):
        tpl.match({'items': list(range(500))})
    assert 'budget' in caplog.text.lower()


def test_repeated_aliases_are_allowed_but_expansion_is_bounded(tmp_path):
    path = tmp_path / 'aliases.yaml'
    path.write_text('rules: []\na: &a [1, 2]\nb: *a\n')
    assert BehaviorTemplate.from_path(path).match({}) is None
    path.write_text('rules: []\na: &a [' + ','.join(['1'] * 100) + ']\n' +
                    '\n'.join(f'x{i}: [{",".join(["*a"] * 100)}]' for i in range(110)))
    with pytest.raises(TemplateError, match='budget'):
        BehaviorTemplate.from_path(path)


@pytest.mark.timeout(30)
def test_rule_regex_steps_fail_closed(caplog):
    tpl = BehaviorTemplate({'rules': [{
        'id': 'regex', 'match': {'name_pattern': '(a+)+$'}, 'behavior': {'kind': 'step.model'},
    }]})
    with limits.event_budget() as budget:
        with pytest.raises(limits.BudgetError):
            tpl.match({'name': 'a' * 10000 + '!'})
    assert budget.regex_steps > limits.MAX_REGEX_STEPS
    assert 'budget' in caplog.text.lower()


def test_interpolated_output_is_bounded(caplog, monkeypatch):
    monkeypatch.setattr(limits, "MAX_ALLOCATIONS", 262144)
    monkeypatch.setattr(limits, "ALLOCATION_PER_BYTE", 0)
    tpl = BehaviorTemplate({'rules': [{
        'id': 'all', 'match': {}, 'behavior': {'kind': 'step.model', 'properties': {
            'expanded': '{{ value }}' * 200,
        }},
    }]})
    with pytest.raises(limits.BudgetError):
        tpl.match({'value': 'a' * 2000})
    assert 'budget' in caplog.text.lower()


def test_regex_split_output_is_bounded(caplog, monkeypatch):
    monkeypatch.setattr(limits, "WORK_PER_BYTE", 0)
    monkeypatch.setattr(limits, "MAX_ALLOCATIONS", 262144)
    monkeypatch.setattr(limits, "ALLOCATION_PER_BYTE", 0)
    with pytest.raises(limits.BudgetError):
        mapping("split('()()()()()', raw['text'])").match({'text': 'a' * 60000})
    assert 'budget' in caplog.text.lower()


@pytest.mark.parametrize('pattern', ['a{10001}', 'a{,10001}', '(a{101}){101}', 'a' * 4097])
def test_oversized_regex_compilation_is_rejected_before_allocation(caplog, pattern):
    # Reject large repeat bounds before compiling or matching the pattern.
    with pytest.raises(limits.BudgetError):
        mapping("search(raw['pattern'], 'a')").match({'pattern': pattern})
    assert 'budget' in caplog.text.lower()


@pytest.mark.parametrize('function', ['list', 'dict', 'set', 'sorted', 'min', 'max', 'any', 'all'])
def test_native_collection_calls_share_iteration_limits(function, caplog, monkeypatch):
    monkeypatch.setattr(limits, "MAX_ITERATIONS", 1000)
    monkeypatch.setattr(limits, "WORK_PER_BYTE", 0)
    with pytest.raises(limits.BudgetError):
        mapping(f'{function}(raw["items"])').match({'items': {str(i): i for i in range(1200)}})
    assert 'budget' in caplog.text.lower()


def test_regex_keeps_standard_library_ascii_flags():
    assert mapping(r"search(r'\w+', 'é', 0, 256)").match({})['properties']['value'] == ''


def test_format_two_invalid_rule_id_is_a_template_error():
    with pytest.raises(TemplateError):
        BehaviorTemplate({'format_version': 2, 'rules': [{'id': [], 'match': {}, 'behavior': {}}]})


def test_literal_output_within_size_budget_needs_no_regex_work():
    value = 'a' * 200000
    tpl = BehaviorTemplate({'rules': [{
        'id': 'literal', 'match': {}, 'behavior': {
            'kind': 'step.model', 'properties': {'value': value},
        },
    }]})
    assert tpl.match({})['properties']['value'] == value
