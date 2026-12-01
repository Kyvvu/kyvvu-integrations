"""The bounded regex subset preserves Python's observable matching semantics."""
import re

import pytest

from kyvvu_templates import BehaviorTemplate, TemplateError


def evaluate(expression, **raw):
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {
            'kind': 'step.unknown', 'properties': {'value': {'$expr': expression}},
        },
    }]})
    result = template.match(raw)
    assert result is not None
    return result['properties']['value']


@pytest.mark.parametrize('pattern,text', [
    ('aa(?=b)', 'aaab'), ('a|ab', 'ab'), ('ab|a', 'ab'), ('(a+)+$', 'aaaa!'),
    ('(a?)*', 'aa'), ('(a*)*', 'aa'), ('(a|b)+', 'abb'),
    ('(ab)?(c)', 'c'), ('x*', 'abxd'), ('x*?', 'xx'), ('a*|b', 'ba'),
    ('(a|)', 'aa'), ('a{1,3}?', 'aaaa'), ('(a){2,3}', 'aaaa'),
    ('(?=(a+))a', 'aa'), ('(?!ab)a', 'acab'), ('(?<=a)b', 'abb'),
    ('(?<!a)b', 'abb'), ('(?i:a)(?-i:b)', 'Ab'),
    (r'\b\w+\b', ' é abc '), ('^a$', 'a\n'), ('(?m:^a$)', 'x\na\nb'),
    ('(?s:.)', '\n'), ('[^x]+', 'abcx'), ('()()()', 'ab'),
])
def test_search_fullmatch_split_and_sub_agree_with_python(pattern, text):
    match = re.search(pattern, text)
    assert evaluate("search(raw['pattern'], raw['text'])", pattern=pattern, text=text) == (match.group() if match else '')
    assert evaluate("fullmatch(raw['pattern'], raw['text'])", pattern=pattern, text=text) == bool(re.fullmatch(pattern, text))
    assert evaluate("split(raw['pattern'], raw['text'])", pattern=pattern, text=text) == re.split(pattern, text)
    assert evaluate("sub(raw['pattern'], '-', raw['text'])", pattern=pattern, text=text) == re.sub(pattern, '-', text)
    for group in range(1, re.compile(pattern).groups + 1):
        assert evaluate("search(raw['pattern'], raw['text'], raw['group'])", pattern=pattern, text=text, group=group) == (
            (match.group(group) or '') if match else '')


def test_replacement_backreferences():
    assert evaluate(r"sub('(a)(b)?', r'\2-\1', 'a ab')") == '-a b-a'


@pytest.mark.parametrize('pattern', [r'(a)\1', '(a)?(?(1)b|c)', '(?>a)', 'a++'])
def test_unsupported_regex_control_flow_is_rejected_at_load(pattern):
    with pytest.raises(TemplateError, match='bounded subset'):
        BehaviorTemplate({'rules': [{
            'id': 'all', 'match': {'name_pattern': pattern}, 'behavior': {'kind': 'step.unknown'},
        }]})


def test_regex_steps_are_shared_across_calls_and_reset_per_event(caplog, monkeypatch):
    from kyvvu_templates import limits

    # One no-match search fits; two searches in the same event exceed the cap.
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 10_000)
    pattern = 'z'
    text = 'a' * (limits.MAX_REGEX_STEPS // 5)
    assert evaluate("search(raw['pattern'], raw['text'])", pattern=pattern, text=text) == ''
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {'kind': 'step.unknown', 'properties': {
            'value': {'$expr': "search('z', raw['text']) + search('z', raw['text']) + search('z', raw['text'])"},
        }},
    }]})
    assert template.match({'text': text}) is None
    assert 'budget' in caplog.text.lower()
    assert template.match({'text': 'short'})['properties']['value'] == ''


def test_search_named_capture():
    assert evaluate("search('(?P<value>a)', 'a', 'value')") == 'a'


def test_queued_alternatives_consume_budget_before_first_match(monkeypatch, caplog):
    from kyvvu_templates import limits

    pattern = '(?:' + '|'.join(f'a{i}' for i in range(100)) + ')' + '(x)' * 10
    template = BehaviorTemplate({'rules': [{
        'id': 'all', 'match': {'name_pattern': pattern}, 'behavior': {'kind': 'step.unknown'},
    }]})
    context = {'name': 'a0' + 'x' * 10}
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 2500)
    assert template.match(context) is None
    assert 'regex step budget' in caplog.text.lower()
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 10000)
    assert template.match(context) == {'kind': 'step.unknown'}
