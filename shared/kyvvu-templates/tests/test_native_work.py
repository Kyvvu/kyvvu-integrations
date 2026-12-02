"""Native operations must pay for scans and preserve deterministic order."""
import itertools
import json
import os
import shlex
import subprocess
import sys

import pytest

from kyvvu_templates import limits
from kyvvu_templates.expressions import render


def evaluate(expression, raw):
    with limits.event_budget(context=raw) as budget:
        result = render({'$expr': expression}, {'raw': raw})
    return result, budget


def test_shell_tokenizer_differential():
    # Includes adjacent quotes, empty tokens, escapes, shell punctuation and newlines.
    alphabet = ['a', ' ', '\t', '\n', "'", '"', '\\', '#', '$', ';']
    for size in range(5):
        for parts in itertools.product(alphabet, repeat=size):
            value = ''.join(parts)
            try:
                expected = shlex.split(value)
            except ValueError:
                expected = []
            assert evaluate('shell_words(raw)', value)[0] == expected, repr(value)


def test_shell_tokenizer_work_scales_with_characters():
    runs = [evaluate('shell_words(raw)', 'a' * n) for n in (10000, 40000)]
    for (result, budget), n in zip(runs, (10000, 40000), strict=True):
        assert result == ['a' * n]
        # One tokenizer transition per character, charged even within a long token.
        assert budget.operations >= n
    assert runs[1][1].operations <= 4 * runs[0][1].operations


@pytest.mark.parametrize('container', ['raw["mapping"].values()', 'list(raw["mapping"].values())', 'raw["items"]'])
def test_membership_pays_for_every_scanned_element(container):
    raw = {'mapping': {str(i): i for i in range(200)}, 'items': list(range(200))}
    result, budget = evaluate(f'len([x for x in raw["items"] if -1 in {container}])', raw)
    assert result == 0
    assert budget.operations + budget.allocations >= 200 * 200


def test_colliding_integers_dedupe_in_insertion_order():
    values = [i * sys.hash_info.modulus for i in range(4000)]
    result, budget = evaluate('list(set(raw))', values + values)
    assert result == values
    assert budget.iterations >= len(values) * 2


def test_set_results_and_counts_are_hash_seed_independent():
    code = '''import json
from kyvvu_templates import limits
from kyvvu_templates.expressions import render
with limits.event_budget(context={'items': ['a', 'bb', 'ccc', 'dddd']}) as b:
 r = render({'$expr': 'len(first(set(raw["items"])))'}, {'raw': {'items': ['a', 'bb', 'ccc', 'dddd']}})
print(json.dumps([r, b.operations, b.iterations, b.allocations, b.regex_steps]))
'''
    results = [subprocess.check_output([sys.executable, '-c', code], text=True,  # noqa: S603 - fixed local program
               env={**os.environ, 'PYTHONHASHSEED': seed}) for seed in ('1', '2', '3')]
    assert len(set(results)) == 1
    assert json.loads(results[0])[0] == 1


def test_cached_view_membership_charges_each_scan():
    with limits.event_budget(context={'items': list(range(400))}) as budget:
        scope = {'items': list(range(400)), 'vals': {str(i): i for i in range(400)}.values()}
        result = render({'$expr': 'len([x for x in items if -1 in vals])'}, scope)
    assert result == 0
    assert budget.operations + budget.allocations >= 400 * 400


@pytest.mark.parametrize('expression', [
    'dict(raw)', '{k: 1 for k in raw}',
])
def test_numeric_dictionary_collisions_are_charged(expression):
    values = [i * sys.hash_info.modulus for i in range(3000)]
    raw = [(v, 1) for v in values] if expression == 'dict(raw)' else values
    with pytest.raises(limits.BudgetError):
        evaluate(expression, raw)


@pytest.mark.parametrize(('expression', 'expected'), [
    ('sorted([10, 2], key=str)', [10, 2]),
    ('min([True, 1])', True),
    ('max([True, 1])', True),
    ('{True, 1, 1.0, "1"}', [True, '1']),
])
def test_ordering_and_dedupe_semantics(expression, expected):
    with limits.event_budget():
        result = render({'$expr': expression}, {})
    assert result == expected
    assert type(result) is type(expected)


def test_membership_comparison_proxy_is_bounded_by_charged_work():
    comparisons = 0

    class CountedInt(int):
        def __eq__(self, other):
            nonlocal comparisons
            comparisons += 1
            return super().__eq__(other)

    for n in (100, 400):
        comparisons = 0
        vals = {str(i): CountedInt(i) for i in range(n)}.values()
        with limits.event_budget(context={'items': list(range(n))}) as budget:
            assert render({'$expr': 'len([x for x in items if -1 in vals])'},
                          {'items': list(range(n)), 'vals': vals}) == 0
        assert comparisons == n * n
        assert comparisons <= budget.operations + budget.allocations


def test_dict_value_keyword_remains_a_dictionary_entry():
    assert evaluate('dict(value=raw)', {'x': 1})[0] == {'value': {'x': 1}}


def test_comprehensions_charge_discarded_large_enumerate_indices():
    start = 1 << 8000
    result, budget = evaluate('[1 for unused in enumerate(raw["items"], raw["start"])]',
                              {'items': [None] * 100, 'start': start})
    assert result == [1] * 100
    # enumerate increments a large integer even if the body discards the pair.
    assert budget.allocations >= 100 * (start.bit_length() // 8)


def test_enumerate_membership_charges_yielded_integer_bytes():
    runs = []
    for n in (100, 400):
        result, budget = evaluate('-1 in enumerate(raw["items"], raw["start"])',
                                  {'items': [None] * n, 'start': 1 << (8 * n)})
        assert result is False
        assert budget.iterations >= n
        assert budget.allocations >= n * n
        runs.append(budget.allocations)
    assert runs[1] > 8 * runs[0]


@pytest.mark.parametrize('n', [10000, 40000])
def test_reviewer_enumerate_input_rejects_unbounded_integers(n):
    from kyvvu_templates import BehaviorTemplate

    template = BehaviorTemplate({'format_version': 2, 'context': {
        'found': {'$expr': '-1 in enumerate(raw["items"], raw["start"])'},
    }, 'rules': [{'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
    with pytest.raises(limits.BudgetError, match='integer'):
        template.match({'items': [None] * n, 'start': 1 << (8 * n)})


@pytest.mark.parametrize('expression,expected', [
    ('enumerate(raw)', [(0, 'a'), (1, 'b')]),
    ('len(enumerate(raw))', 2),
    ('str(enumerate(raw))', "[(0, 'a'), (1, 'b')]"),
    ('str([enumerate(raw)])', "[[(0, 'a'), (1, 'b')]]"),
])
def test_iterator_helpers_return_lists(expression, expected):
    assert evaluate(expression, ['a', 'b'])[0] == expected


def test_iterator_representations_are_process_independent():
    code = '''import json
from kyvvu_templates import BehaviorTemplate
t = BehaviorTemplate({'format_version': 2, 'rules': [{'id': 'all', 'match': {},
 'behavior': {'kind': 'step.exec', 'properties': {
 'direct': {'$expr': 'str(enumerate(raw["items"]))'},
 'nested': {'$expr': 'str([enumerate(raw["items"])])'}}}}]})
print(json.dumps(t.match({'items': ['a', 'b']})['properties'], sort_keys=True))
'''
    results = [subprocess.check_output([sys.executable, '-c', code], text=True)  # noqa: S603 - fixed local program
               for _ in range(3)]
    assert len(set(results)) == 1
    assert json.loads(results[0]) == {'direct': "[(0, 'a'), (1, 'b')]", 'nested': "[[(0, 'a'), (1, 'b')]]"}


@pytest.mark.parametrize('expression', ['str(raw)', 'str([raw])'])
def test_string_conversion_rejects_address_bearing_objects(expression):
    with pytest.raises(limits.MappingError, match='representation'):
        evaluate(expression, object())


def test_integer_bound_applies_to_inputs_and_arithmetic_results():
    maximum = (1 << 8192) - 1
    assert evaluate('raw + 0', maximum)[0] == maximum
    for expression, raw in [('raw + 1', maximum), ('-raw', 1 << 8192), ('raw', {'nested': [1 << 8192]})]:
        with pytest.raises(limits.BudgetError, match='integer'):
            evaluate(expression, raw)
