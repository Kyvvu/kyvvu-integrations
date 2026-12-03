"""Keep integration identities and event meaning out of shared Python code."""
import ast
from pathlib import Path
import re

import tomllib
import yaml
from kyvvu_engine import ActionKind

ROOT = Path(__file__).resolve().parents[2]


def integration_sources():
    for folder in ('agents', 'frameworks'):
        for manifest in (ROOT / folder).glob('*/integration.yaml'):
            package = manifest.parent
            project = tomllib.loads((package / 'pyproject.toml').read_text())
            for pattern in project['tool']['setuptools']['packages']['find']['include']:
                module = package / pattern.split('.')[0].rstrip('*')
                if module.is_dir():
                    yield from module.rglob('*.py')


def test_shared_templates_do_not_name_integrations():
    names = set()
    for folder in ('agents', 'frameworks'):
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
    for node in ast.walk(tree):
        literal = isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r'step\.[a-z]+', node.value)
        enum = isinstance(node, ast.Attribute) and node.attr in step_members
        if not (literal or enum):
            continue
        parent = parents.get(node)
        while isinstance(parent, (ast.Attribute, ast.List, ast.Tuple, ast.Set)):
            parent = parents.get(parent)
        if isinstance(parent, ast.Compare):
            continue
        if isinstance(parent, ast.Expr):  # Documentation strings.
            continue
        if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Attribute) and parent.func.attr in ('startswith', 'endswith'):
            continue
        errors.append(node.lineno)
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
                   'kind = template.match(context)["kind"]']:
        assert not step_kind_settings(source), source


def test_shipped_templates_declare_their_context():
    from kyvvu_templates import BehaviorTemplate

    for folder in ('agents', 'frameworks'):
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
