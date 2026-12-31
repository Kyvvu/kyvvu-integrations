"""Check package versions and sibling requirements against VERSIONS."""
import ast
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

root = Path(__file__).resolve().parents[1]
versions = dict(line.split('=', 1) for line in (root / 'VERSIONS').read_text().splitlines()
                if line and not line.startswith('#'))
keys = {'kyvvu': 'SDK', 'kyvvu-engine': 'ENGINE', 'kyvvu-templates': 'TEMPLATES',
        'kyvvu-langchain': 'LANGCHAIN', 'kyvvu-langgraph': 'LANGGRAPH',
        'kyvvu-crewai': 'CREWAI', 'kyvvu-claude': 'CLAUDE', 'kyvvu-acs': 'ACS',
        'kyvvu-hermes': 'HERMES', 'kyvvu-claude-desktop': 'CLAUDE_DESKTOP'}
for project in sorted(root.glob('*/*/pyproject.toml')):
    config = tomllib.loads(project.read_text())
    metadata = config['project']
    if metadata['name'] in keys:
        module = config['tool']['setuptools']['dynamic']['version']['attr'].split('.')[0]
        tree = ast.parse((project.parent / module / '__version__.py').read_text())
        actual = next(ast.literal_eval(node.value) for node in tree.body
                      if isinstance(node, ast.Assign) and any(
                          isinstance(target, ast.Name) and target.id == '__version__' for target in node.targets))
        assert actual == versions[keys[metadata['name']] + '_VERSION'], project
    for declaration in metadata.get('dependencies', []):
        requirement = Requirement(declaration)
        if requirement.name in keys:
            assert Version(versions[keys[requirement.name] + '_VERSION']) in requirement.specifier, declaration
print('Package versions and sibling requirements agree with VERSIONS')
