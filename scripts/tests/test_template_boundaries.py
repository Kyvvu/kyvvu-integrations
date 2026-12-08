"""Keep integration identities and event meaning out of shared Python code."""
import ast
from pathlib import Path
import re

import tomllib
import yaml
from kyvvu_engine import ActionKind

ROOT = Path(__file__).resolve().parents[2]


def integration_sources():
    for folder in ('harnesses', 'frameworks'):
        for manifest in (ROOT / folder).glob('*/integration.yaml'):
            package = manifest.parent
            project = tomllib.loads((package / 'pyproject.toml').read_text())
            for pattern in project['tool']['setuptools']['packages']['find']['include']:
                module = package / pattern.split('.')[0].rstrip('*')
                if module.is_dir():
                    yield from module.rglob('*.py')


def test_shared_templates_do_not_name_integrations():
    names = set()
    for folder in ('harnesses', 'frameworks'):
        for manifest in (ROOT / folder).glob('*/integration.yaml'):
            metadata = yaml.safe_load(manifest.read_text())
            project = tomllib.loads((manifest.parent / 'pyproject.toml').read_text())
            names.update((metadata['name'], project['project']['name'], metadata[metadata['kind']]))
            names.update(project['tool']['setuptools']['packages']['find']['include'])
    # The decorator distribution/import is the product name, used by shared APIs.
    names = {name.rstrip('.*').lower() for name in names} - {'kyvvu'}
    errors = []
    for path in (ROOT / 'shared/kyvvu-templates/kyvvu_templates').rglob('*.py'):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            for name in names:
                spelling = r'[-_ ]*'.join(map(re.escape, re.split(r'[-_ ]+', name)))
                if re.search(r'(?<![a-z0-9])' + spelling + r'(?![a-z0-9])', line.lower()):
                    errors.append(f'{path.relative_to(ROOT)}:{number}: {name}')
    assert not errors, '\n'.join(errors)


def step_kind_settings(source):
    """Find literal assignments, including enum aliases, while allowing inspection."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    errors = []
    step_members = {kind.name for kind in ActionKind if kind.value.startswith('step.')}
    def kind_target(target):
        if isinstance(target, ast.Name):
            return target.id in ('kind', 'action_kind', 'step_kind')
        if isinstance(target, ast.Attribute):
            return target.attr == 'kind'
        if isinstance(target, ast.Subscript):
            return isinstance(target.slice, ast.Constant) and target.slice.value == 'kind'
        if isinstance(target, (ast.List, ast.Tuple)):
            return any(kind_target(item) for item in target.elts)
        return False

    for node in ast.walk(tree):
        literal = isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r'step\.[a-z]+', node.value)
        enum = isinstance(node, ast.Attribute) and node.attr in step_members
        if not (literal or enum):
            continue
        child = node
        parent = parents.get(child)
        while parent is not None:
            write = False
            if isinstance(parent, ast.Compare):
                break
            if isinstance(parent, ast.Dict):
                # A context kind or an event-to-kind table, not a diagnostic message.
                write = any(value is child and isinstance(key, ast.Constant)
                            and isinstance(key.value, str)
                            and (key.value == 'kind' or key.value.startswith('on_'))
                            for key, value in zip(parent.keys, parent.values))
                if not write:
                    break
            elif isinstance(parent, ast.keyword):
                write = parent.arg == 'kind'
                if not write:
                    break
            elif isinstance(parent, (ast.Assign, ast.AnnAssign)):
                targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
                write = any(kind_target(target) for target in targets)
            elif isinstance(parent, ast.Call):
                func = parent.func
                name = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ''
                write = name == 'add_step' and bool(parent.args) and parent.args[0] is child
                if not write:
                    break
            if write:
                errors.append(node.lineno)
                break
            child, parent = parent, parents.get(parent)
    return errors


def test_integrations_set_step_kind_only_in_templates():
    errors = [f'{path.relative_to(ROOT)}:{line}: step kind belongs in the template'
              for path in set(integration_sources()) for line in step_kind_settings(path.read_text())]
    assert not errors, '\n'.join(sorted(errors))


def test_guard_recognizes_kind_writes_and_allows_inspection():
    writes = [
        'context = {"kind": "step.model"}',
        'context["kind"] = "step.model"',
        'kind = "step.model" if event == "start" else "step.resource"',
        'Behavior(kind=ActionKind.step_model)',
        'add_step(ActionKind.step_gate)',
        'mapping = {"on_start": "step.model"}',
    ]
    for source in writes:
        assert step_kind_settings(source), source
    for source in ['if action.kind == "step.model": pass',
                   'if action.kind is ActionKind.step_gate: pass',
                   '"""Example: step.model"""',
                   'context = {"kind": caller_kind}',
                   'kind = template.match(context)["kind"]',
                   'logger.warning("step.model")',
                   'message = "step.model"',
                   'diagnostics = {"detail": "step.model"}']:
        assert not step_kind_settings(source), source


def test_shipped_templates_declare_their_context():
    from kyvvu_templates import BehaviorTemplate

    for folder in ('harnesses', 'frameworks'):
        for path in (ROOT / folder).glob('*/**/templates/*.template.yaml'):
            data = yaml.safe_load(path.read_text())
            assert data['context_keys'], path
            template = BehaviorTemplate(data)
            roots = {key.split('.')[0] for rule in template.rules for key in rule['match']
                     if not key.endswith('_pattern')}
            assert roots <= template.context_keys, path


def test_identity_guard_discovers_new_integrations(tmp_path, monkeypatch):
    import pytest

    package = tmp_path / 'frameworks/kyvvu-new-host'
    package.mkdir(parents=True)
    (package / 'integration.yaml').write_text('name: new-host\nkind: framework\nframework: NewHost\n')
    (package / 'pyproject.toml').write_text(
        '[project]\nname = "kyvvu-new-host"\n'
        '[tool.setuptools.packages.find]\ninclude = ["kyvvu_new_host*"]\n'
    )
    shared = tmp_path / 'shared/kyvvu-templates/kyvvu_templates'
    shared.mkdir(parents=True)
    monkeypatch.setitem(test_shared_templates_do_not_name_integrations.__globals__, 'ROOT', tmp_path)
    for name in ('kyvvu-new-host', 'NewHost', 'new-host', 'kyvvu_new_host'):
        (shared / 'schema.py').write_text(f'# {name}\n')
        with pytest.raises(AssertionError, match=name.lower()):
            test_shared_templates_do_not_name_integrations()


def test_kind_guard_detects_reintroduced_context_assignment(tmp_path, monkeypatch):
    import pytest

    source = tmp_path / 'adapter.py'
    source.write_text('context = {"event": event, "kind": "step.model"}\n')
    monkeypatch.setitem(test_integrations_set_step_kind_only_in_templates.__globals__, 'ROOT', tmp_path)
    monkeypatch.setitem(test_integrations_set_step_kind_only_in_templates.__globals__,
                        'integration_sources', lambda: [source])
    with pytest.raises(AssertionError, match='adapter.py:1: step kind belongs in the template'):
        test_integrations_set_step_kind_only_in_templates()


def test_shipped_template_overlays_inherit_every_previous_context_kind():
    from kyvvu_templates import BehaviorTemplate

    common = {
        'on_llm_start': 'step.model', 'on_chat_model_start': 'step.model',
        'on_retriever_start': 'step.resource', 'on_tool_start': 'step.resource',
        'on_custom_event': 'step.unknown',
        'on_message_in': 'step.message', 'on_message_out': 'step.message',
    }
    cases = {
        'langchain': common,
        'langgraph': {**common, 'on_interrupt': 'step.gate'},
        'crewai': {
            'native_gate': 'step.gate',
            'llm_call_started': 'step.model', 'tool_usage_started': 'step.resource',
            'on_message_in': 'step.message', 'on_message_out': 'step.message',
        },
    }
    for name, events in cases.items():
        path = ROOT / f'frameworks/kyvvu-{name}/kyvvu_{name}/templates/{name}.template.yaml'
        base = BehaviorTemplate.from_path(path)
        for event, kind in events.items():
            context = {'event': event, 'name': 'operation'}
            for version in (1, 2):
                # On origin/main these callback kinds were context only: omitting
                # their rules left them unmatched. Only native_gate bypassed it.
                empty = base.overlay({'format_version': version, 'rules': []})
                expected = base.match(context) if event == 'native_gate' else None
                assert empty.match(context) == expected, (name, event, version)
                for extend in (False, True):
                    overlay = base.overlay({'format_version': version, 'rules': [{
                        'id': 'existing-overlay', 'match': {'kind': kind},
                        'behavior': {'kind': kind, 'step_name': 'overlay-won'},
                    }]}, extend=extend)
                    result = overlay.match(context)
                    assert result is not None, (name, event, version, extend)
                    assert result['step_name'] == 'overlay-won', (name, event, version, extend)


def test_replacements_keep_only_previously_untemplated_events():
    from kyvvu_templates import BehaviorTemplate

    retained = {
        'crewai': {'native_gate'},
        'claude-code': {'native_gate', 'input_denial'},
        'acs': {'native_gate'},
    }
    for folder in ('harnesses', 'frameworks'):
        for path in (ROOT / folder).glob('*/**/templates/*.template.yaml'):
            base = BehaviorTemplate.from_path(path)
            package = path.parents[2]
            captures = yaml.safe_load((package / 'events/captured.yaml').read_text())['cases']
            for version in (1, 2):
                replacement = base.overlay({'format_version': version, 'rules': []})
                for case in captures:
                    context = case['context']
                    kept = retained.get(base.name, set()) | (set(base._data.get('legacy_protected_rules', [])) if version == 1 else set())
                    expected = base.match(context) if case['rule'] in kept else None
                    assert replacement.match(context) == expected, (path, case['id'], version)


def test_complete_legacy_replacement_keeps_the_native_gate_mapping():
    from kyvvu_templates import BehaviorTemplate

    package = ROOT / 'frameworks/kyvvu-crewai'
    base = BehaviorTemplate.from_path(package / 'kyvvu_crewai/templates/crewai.template.yaml')
    # Copied verbatim from origin/main at 0a1c073d6d962958ee5ba74cdfca97bcb73baaf4.
    legacy = BehaviorTemplate.from_path(package / 'tests/fixtures/origin-main.template.yaml')
    for extend in (False, True):
        replacement = base.overlay(legacy, extend=extend)
        context = {'event': 'native_gate', 'name': 'approval'}
        assert legacy.match(context) is None
        assert replacement.match(context) == base.match(context)
