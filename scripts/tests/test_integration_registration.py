"""Installed integrations own their engine metadata and CLI catalogue entries."""
import os
import subprocess
import sys

import pytest
from importlib.metadata import distribution

PACKAGES = [
    ('kyvvu', 'kyvvu', 'decorator', 'framework', 'pip install -U kyvvu', ('kyvvu',)),
    ('kyvvu-langchain', 'kyvvu_langchain', 'langchain', 'framework',
     'pip install -U kyvvu-langchain', ('kyvvu_langchain', 'langchain', 'langchain_core')),
    ('kyvvu-langgraph', 'kyvvu_langgraph', 'langgraph', 'framework',
     'pip install -U kyvvu-langgraph', ('kyvvu_langgraph', 'langgraph')),
    ('kyvvu-crewai', 'kyvvu_crewai', 'crewai', 'framework',
     'pip install -U kyvvu-crewai', ('kyvvu_crewai', 'crewai')),
    ('kyvvu-pydantic-ai', 'kyvvu_pydantic_ai', 'pydantic-ai', 'framework',
     'pip install -U kyvvu-pydantic-ai', ('kyvvu_pydantic_ai', 'pydantic_ai')),
    ('kyvvu-claude', 'kyvvu_claude', 'claude', 'harness',
     'uv tool upgrade kyvvu-claude', ('kyvvu_claude',)),
    ('kyvvu-acs', 'kyvvu_acs', 'acs', 'harness', 'uv tool upgrade kyvvu-acs', ('kyvvu_acs',)),
]


@pytest.mark.parametrize('dist,module,entry,kind,command,prefixes', PACKAGES)
def test_installed_cli_provider_contract(dist, module, entry, kind, command, prefixes, tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path))
    [point] = [point for point in distribution(dist).entry_points
               if point.group == 'kyvvu.cli_plugins' and point.name == entry]
    provider = point.load()
    assert provider.kind == kind
    hint = provider.install_hint
    assert isinstance(hint, str) and hint.strip() and '\n' not in hint
    assert dist in hint
    if kind == 'harness' or entry == 'decorator':
        import typer
        assert isinstance(provider.app, typer.Typer)


@pytest.mark.parametrize('modern', [False, True], ids=['pinned-engine', 'new-engine'])
@pytest.mark.parametrize('dist,module,entry,kind,command,prefixes', PACKAGES)
def test_integration_registers_with_both_engine_signatures(dist, module, entry, kind, command, prefixes, modern, tmp_path):
    # Fresh interpreters include import-time registration and keep ACS's lazy boundary intact.
    script = f'''
import importlib
import warnings
import kyvvu_engine
calls = []
if {modern!r}:
    def register(name, version, *, sdk_version=None, upgrade_command=None, warning_modules=()):
        calls.append((name, version, sdk_version, upgrade_command, warning_modules))
else:
    original = kyvvu_engine.register_client
    def register(name, version, *, sdk_version=None):
        original(name, version, sdk_version=sdk_version)
        calls.append((name, version, sdk_version))
kyvvu_engine.register_client = register
with warnings.catch_warnings(record=True) as caught:
    package = importlib.import_module({module!r})
    if {module!r} == 'kyvvu_acs':
        package.register_client_once()
    assert not caught, caught
assert calls and calls[-1][0] == {dist!r}, calls
assert calls[-1][1], calls
if {modern!r}:
    assert calls[-1][3] == {command!r}, calls
    assert calls[-1][4] == {prefixes!r}, calls
if {dist!r} == 'kyvvu':
    assert calls[-1][2] == package.__version__, calls
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, env={
        **os.environ, 'OTEL_SDK_DISABLED': 'true', 'XDG_DATA_HOME': str(tmp_path),
    })
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('dist,module,entry,kind,command,prefixes', PACKAGES)
def test_registered_upgrade_guidance_from_installed_engine(dist, module, entry, kind, command, prefixes, tmp_path):
    script = f'''
import importlib
from inspect import signature
from kyvvu_engine import register_client
from kyvvu_engine.compat import client_name, recorded_refusal
package = importlib.import_module({module!r})
if {module!r} == 'kyvvu_acs':
    package.register_client_once()
assert client_name().startswith({dist!r} + '/'), client_name()
if 'upgrade_command' in signature(register_client).parameters:
    assert recorded_refusal().upgrade == {command!r}, recorded_refusal()
'''
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, env={
        **os.environ, 'OTEL_SDK_DISABLED': 'true', 'XDG_DATA_HOME': str(tmp_path),
    })
    assert result.returncode == 0, result.stdout + result.stderr
