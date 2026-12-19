"""The checkout is a complete integration workspace with one reviewed engine pin."""
import json
import tomllib
from pathlib import Path

from workspace_support import integration_names, shared_names

ROOT = Path(__file__).resolve().parents[2]


def test_workspace_contains_every_package_and_only_the_external_engine():

    workspace = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    pin = (ROOT / 'engine-source.pin').read_text().strip()
    source = workspace['tool']['uv']['sources']['kyvvu-engine']
    assert source['rev'] == pin
    assert source['subdirectory'] == 'kyvvu-engine'
    assert len(pin) == 40
    assert json.loads((ROOT / 'scripts/public-content.json').read_text())['engine_source_revision'] == pin
    assert not (ROOT / 'kyvvu-engine').exists()
    expected = integration_names(ROOT) | shared_names(ROOT) | {"kyvvu-integration-tests"}
    # Only the engine may come from outside this checkout.
    for name, dependency in workspace["tool"]["uv"]["sources"].items():
        assert name == "kyvvu-engine" or (name in expected and dependency == {"workspace": True})
    projects = {
        tomllib.loads(path.read_text())['project']['name']
        for pattern in workspace['tool']['uv']['workspace']['members']
        for path in ROOT.glob(pattern + '/pyproject.toml')
    }
    assert projects == expected
    assert "kyvvu-engine" not in projects
    assert len(list(ROOT.rglob('uv.lock'))) == 1
    # Build adapters must remain standalone and match their canonical source.
    canonical = (ROOT / 'scripts/build_backend.py').read_bytes()
    for backend in ROOT.glob('*/*/_build_backend.py'):
        assert backend.read_bytes() == canonical


def test_workspace_discovers_new_packages_and_rejects_missing_or_external_ones(tmp_path, monkeypatch):
    import pytest

    for relative in ["engine-source.pin", "scripts/public-content.json", "scripts/build_backend.py", "uv.lock"]:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    for relative, name in [("frameworks/new", "kyvvu-new"), ("harnesses/new", "kyvvu-new-agent"),
                           ("shared/kyvvu-templates", "kyvvu-templates"),
                           ("utilities/integration-tests", "kyvvu-integration-tests")]:
        package = tmp_path / relative
        package.mkdir(parents=True)
        (package / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n')
        if relative.startswith(("frameworks/", "harnesses/")):
            (package / "integration.yaml").write_text("name: new\n")
    project = tmp_path / "pyproject.toml"
    original = (ROOT / "pyproject.toml").read_text()
    project.write_text(original)
    monkeypatch.setitem(test_workspace_contains_every_package_and_only_the_external_engine.__globals__, "ROOT", tmp_path)
    test_workspace_contains_every_package_and_only_the_external_engine()
    project.write_text(original.replace('"harnesses/*", ', ''))
    with pytest.raises(AssertionError):
        test_workspace_contains_every_package_and_only_the_external_engine()
    project.write_text(original + '\n[tool.uv.sources.kyvvu-cli]\ngit = "https://example.com/cli"\n')
    with pytest.raises(AssertionError):
        test_workspace_contains_every_package_and_only_the_external_engine()
