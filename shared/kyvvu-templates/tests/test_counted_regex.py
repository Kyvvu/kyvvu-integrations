"""The bounded regex subset preserves Python's observable matching semantics."""
import re
import subprocess
import sys
import textwrap

import pytest

from kyvvu_templates import BehaviorTemplate, TemplateError, limits


@pytest.mark.parametrize('module', ['re._parser', 're._compiler'])
@pytest.mark.parametrize('failure', ['missing', 'incompatible'])
def test_cold_import_with_unavailable_private_regex_api(module, failure):
    script = textwrap.dedent('''
        import importlib
        import sys
        from types import SimpleNamespace

        original = importlib.import_module
        def unavailable(name, *args, **kwargs):
            if name == sys.argv[1]:
                if sys.argv[2] == 'missing':
                    raise ImportError('simulated unavailable private module')
                return SimpleNamespace()
            return original(name, *args, **kwargs)
        importlib.import_module = unavailable

        import kyvvu_templates
        from kyvvu_templates.bounded_regex import compile_pattern
        from kyvvu_templates.helpers import interpolate

        for operation in (lambda: compile_pattern('cold-probe').search('cold-probe'),
                          lambda: interpolate('{{ value }}', {'value': 'a'})):
            try:
                operation()
            except kyvvu_templates.TemplateError as exc:
                assert 'regex parser/compiler incompatibility' in str(exc), str(exc)
            else:
                raise AssertionError('regex use must fail closed')
    ''')
    result = subprocess.run(  # noqa: S603 - Fixed local script and interpreter, no external input.
        [sys.executable, '-c', script, module, failure], capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def evaluate(expression, **raw):
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {
            'kind': 'step.unknown', 'properties': {'value': {'$expr': expression}},
        },
    }]})
    result = template.match(raw)
    assert result is not None
    return result['properties']['value']


@pytest.mark.parametrize('expression,expected', [
    ("search('a # (', 'a', 0, 64)", 'a'),
    ("search('a # (', 'a', flags=64)", 'a'),
    ("split('a # (', 'a', 0, 64)", ['', '']),
    ("split('a # (', 'a', flags=64)", ['', '']),
    ("sub('a # (', 'b', 'a', 0, 64)", 'b'),
    ("sub('a # (', 'b', 'a', flags=64)", 'b'),
    ("search('a # (', 'a', flags=raw['flags'])", 'a'),
    ("split('a # (', 'a', 0, raw['flags'])", ['', '']),
    ("sub('a # (', 'b', 'a', flags=raw['flags'])", 'b'),
])
def test_literal_validation_uses_call_flags(expression, expected):
    assert evaluate(expression, flags=64) == expected


def test_unknown_flags_defer_literal_validation_to_runtime(caplog):
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {
            'kind': 'step.unknown', 'properties': {
                'value': {'$expr': "search('(?>a)', 'a', flags=raw['flags'])"},
            },
        },
    }]})
    with pytest.raises(limits.BudgetError):
        template.match({'flags': 0})
    assert 'bounded subset' in caplog.text


@pytest.mark.parametrize('call', [
    "search(pattern={pattern!r}, text='a')",
    "fullmatch(p={pattern!r}, s='a')",
    "split(pattern={pattern!r}, text='a')",
    "sub(pattern={pattern!r}, replacement='b', text='a')",
])
@pytest.mark.parametrize('pattern', ['(?>a)', '('])
def test_keyword_literal_regex_is_rejected_at_load(call, pattern):
    with pytest.raises(TemplateError, match='Invalid expression regex'):
        BehaviorTemplate({'format_version': 2, 'rules': [{
            'id': 'all', 'match': {}, 'behavior': {
                'kind': 'step.unknown', 'properties': {'value': {'$expr': call.format(pattern=pattern)}},
            },
        }]})


@pytest.mark.parametrize('expression,expected', [
    ("search(text='a', pattern='a # (', flags=64)", 'a'),
    ("fullmatch(s='a', p='a')", True),
    ("split(text='a', pattern='a # (', flags=64)", ['', '']),
    ("sub(text='a', replacement='b', pattern='a # (', flags=64)", 'b'),
])
def test_keyword_literal_regex_uses_callable_parameters(expression, expected):
    assert evaluate(expression) == expected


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
    monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 10_000)
    pattern = 'z'
    text = 'a' * (limits.MAX_REGEX_STEPS // 6)
    assert evaluate("search(raw['pattern'], raw['text'])", pattern=pattern, text=text) == ''
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {'kind': 'step.unknown', 'properties': {
            'value': {'$expr': "search('z', raw['text']) + search('z', raw['text']) + search('z', raw['text'])"},
        }},
    }]})
    with pytest.raises(limits.BudgetError):
        template.match({'text': text})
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
    monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 2500)
    with pytest.raises(limits.BudgetError):
        template.match(context)
    assert 'regex step budget' in caplog.text.lower()
    monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 10000)
    assert template.match(context) == {'kind': 'step.unknown'}


def test_instruction_hash_work_is_bounded_by_counter(monkeypatch):
    from kyvvu_templates import limits, regex_vm
    from kyvvu_templates.bounded_regex import compile_pattern

    visits = 0
    original = regex_vm._Atom.__hash__

    def counted_hash(atom):
        nonlocal visits
        visits += 1
        return original(atom)

    monkeypatch.setattr(regex_vm._Atom, '__hash__', counted_hash)
    pattern = compile_pattern('a*(?:z|' + '|'.join('b' + str(i) for i in range(80)) + ')')
    with limits.event_budget() as budget:
        assert pattern.fullmatch('a' * 100 + 'z') is not None
    # Instrument leaf hashes to detect recursive traversal of unvisited branches.
    assert visits <= budget.regex_steps


@pytest.mark.parametrize('pattern,text,flags', [
    ('(?-i:a)', 'A', re.I), ('(?i:a)(?-i:b)', 'AB', 0),
    ('(?-s:.)', '\n', re.S), ('(?s:.)(?-s:.)', '\n\n', 0),
    ('(?-m:^a)', 'x\na', re.M), ('(?m:^a$)', 'x\na\nb', 0),
    (r'(?a:\w)', 'é', 0), (r'(?u:\w)', 'é', re.A),
    (r'(?a:\w(?u:\w))', 'aé', 0), (r'(?a:\b)é', 'é', 0),
    ('(?a:(?i:k))', 'K', 0), ('(?u:(?i:k))', 'K', re.A),
])
def test_scoped_flags_agree_with_python(pattern, text, flags):
    from kyvvu_templates.bounded_regex import compile_pattern

    expected = re.compile(pattern, flags)
    actual = compile_pattern(pattern, flags)
    for method in ('search', 'fullmatch', 'finditer'):
        if method == 'finditer':
            assert [(m.spans[0], m.groups()) for m in actual.finditer(text)] == [
                (m.span(), m.groups()) for m in expected.finditer(text)]
        else:
            left, right = getattr(actual, method)(text), getattr(expected, method)(text)
            assert ((left.spans[0], left.groups()) if left else None) == ((right.span(), right.groups()) if right else None)


@pytest.mark.parametrize('repeat', ['+?', '{1,2}?', '+', '{2,3}?'])
def test_required_empty_iteration_retains_captures(repeat):
    from kyvvu_templates.bounded_regex import compile_pattern

    pattern = r'(?:(?=(a))|a)' + repeat + 'b'
    expected = re.search(pattern, 'ab')
    actual = compile_pattern(pattern).search('ab')
    assert actual is not None and expected is not None
    assert actual.groups() == expected.groups() == ('a',)


@pytest.mark.parametrize('method', ['search', 'fullmatch'])
def test_character_class_size_is_charged(method):
    from kyvvu_templates import limits
    from kyvvu_templates.bounded_regex import compile_pattern

    costs = []
    for size in (10, 4000):
        pattern = compile_pattern('[' + ''.join(chr(0x10000 + 2 * i) for i in range(size)) + ']')
        with limits.event_budget() as budget:
            assert getattr(pattern, method)('a' * 20) is None
        costs.append(budget.regex_steps)
    assert costs[1] >= 100 * costs[0]


@pytest.mark.parametrize('function,args', [
    ('search', "'a'"), ('fullmatch', "'a'"), ('split', "'a'"), ('sub', "'-', 'a'"),
])
@pytest.mark.parametrize('pattern', [r'(a)\1', '(a)?(?(1)b|c)', '(?>a)', 'a++'])
def test_literal_expression_regex_is_rejected_at_load(function, args, pattern):
    with pytest.raises(TemplateError, match='bounded subset'):
        evaluate(f'{function}({pattern!r}, {args})')


def test_private_parser_changed_shape_fails_closed(monkeypatch):
    from kyvvu_templates import regex_vm
    from kyvvu_templates.bounded_regex import compile_pattern

    error = re.compile('regex.*compatib')
    monkeypatch.setattr(regex_vm.importlib.import_module('re._parser'), 'parse', lambda *args: object())
    compile_pattern.cache_clear()
    with pytest.raises(TemplateError, match=error):
        compile_pattern('shape-probe')


def test_private_parser_missing_module_fails_closed(monkeypatch):
    from kyvvu_templates import regex_vm
    from kyvvu_templates.bounded_regex import compile_pattern

    def missing_module(*args):
        raise ImportError('simulated unavailable parser')

    monkeypatch.setattr(regex_vm.importlib, 'import_module', missing_module)
    compile_pattern.cache_clear()
    with pytest.raises(TemplateError, match='regex.*compatib'):
        compile_pattern('import-probe')


def test_seeded_supported_regex_differential():
    import random

    from kyvvu_templates.bounded_regex import compile_pattern

    rng = random.Random(19)  # noqa: S311 - Reproducible differential test, no security use.

    def pattern(depth):
        if depth == 0:
            return rng.choice(['a', 'b', '', '[ab]', '[^b]', '[a-c]', '.', '^', '$', r'\w', r'\b', '(?<=a)b', '(?<!b)a'])
        child = pattern(depth - 1)
        choice = rng.randrange(7)
        if choice == 0:
            return '(' + child + ')'
        if choice == 1:
            return '(?:' + child + ')' + rng.choice(['*', '+', '?', '{1,2}', '*?', '+?', '{1,2}?'])
        if choice == 2:
            return child + pattern(depth - 1)
        if choice == 3:
            return '(?:' + child + '|' + pattern(depth - 1) + ')'
        if choice == 4:
            return '(?=' + child + ')'
        if choice == 5:
            return '(?!' + child + ')'
        return '(?' + rng.choice(['i', '-i', 's', '-s', 'm', '-m', 'a', 'u']) + ':' + child + ')'

    for _ in range(3000):
        source = pattern(4)
        flags = rng.choice([0, re.I, re.M, re.S, re.A])
        expected = re.compile(source, flags)
        actual = compile_pattern(source, flags)
        for _ in range(3):
            text = ''.join(rng.choices('abAé\n', k=rng.randrange(6)))
            for method in ('search', 'fullmatch', 'finditer'):
                left = list(actual.finditer(text)) if method == 'finditer' else [getattr(actual, method)(text)]
                right = list(expected.finditer(text)) if method == 'finditer' else [getattr(expected, method)(text)]
                assert [(m.spans[0], m.groups()) if m else None for m in left] == [
                    (m.span(), m.groups()) if m else None for m in right], (source, text, flags, method)


def test_private_compiler_changed_result_fails_closed(monkeypatch):
    from kyvvu_templates import regex_vm
    from kyvvu_templates.bounded_regex import compile_pattern

    error = re.compile('regex.*compatib')
    compiler = regex_vm.importlib.import_module('re._compiler')
    monkeypatch.setattr(compiler, 'compile', lambda *args: object())
    compile_pattern.cache_clear()
    with pytest.raises(TemplateError, match=error):
        compile_pattern('compiler-shape-probe')


def test_context_pattern_remains_runtime_validated(caplog):
    template = BehaviorTemplate({'format_version': 2, 'rules': [{
        'id': 'all', 'match': {}, 'behavior': {
            'kind': 'step.unknown', 'properties': {'value': {'$expr': "fullmatch(raw['pattern'], 'a')"}},
        },
    }]})
    with pytest.raises(limits.BudgetError):
        template.match({'pattern': '(?>a)'})
    assert 'bounded subset' in caplog.text
    assert template.match({'pattern': 'a'})['properties']['value'] is True
