"""Published status uses the newest compatible non-yanked stable PyPI engine."""
from kyvvu_integration_tests.engine_baseline import select_release


def test_select_newest_compatible_stable_release():
    releases = {'1.9': [{}], '2.0': [{}], '2.4': [{}], '2.5': [{'yanked': True}],
                '2.6rc1': [{}], '3.0': [{}], '2.7': []}
    assert select_release('kyvvu-engine[serve]>=2,<3', releases) == '2.4'


def test_no_compatible_release_uses_the_pin():
    assert select_release('kyvvu-engine>=2,<3', {'1.0': [{}], '2.0rc1': [{}]}) is None


def test_baseline_installs_release_and_labels_unreleased_pin(tmp_path, monkeypatch):
    from kyvvu_integration_tests import engine_baseline as baseline

    package = tmp_path / 'harnesses/example'
    package.mkdir(parents=True)
    (package / 'pyproject.toml').write_text(
        '[project]\nname = "example"\ndependencies = ["kyvvu-engine[serve]>=2,<3"]\n')
    (tmp_path / 'pyproject.toml').write_text(
        '[tool.uv.sources]\nkyvvu-engine = {git="https://example.org/engine", rev="abc", subdirectory="engine"}\n')
    commands = []
    monkeypatch.setattr(baseline, 'pypi_releases', lambda: {'2.1': [{}]})
    monkeypatch.setattr(baseline.subprocess, 'run', lambda command, **kwargs: commands.append(command))
    assert baseline.install_baseline(tmp_path, package) == '2.1'
    assert 'kyvvu-engine[serve]==2.1' in commands[-1]
    monkeypatch.setattr(baseline, 'pypi_releases', lambda: {})
    assert baseline.install_baseline(tmp_path, package) == 'abc (unreleased)'
    assert 'kyvvu-engine[serve] @ git+https://example.org/engine@abc#subdirectory=engine' in commands[-1]


def test_pypi_missing_project_is_the_only_http_fallback(monkeypatch):
    import pytest
    from urllib.error import HTTPError
    from kyvvu_integration_tests import engine_baseline as baseline

    def unavailable(*args, **kwargs):
        raise HTTPError('https://pypi.org/pypi/kyvvu-engine/json', code, 'unavailable', None, None)

    monkeypatch.setattr(baseline, 'urlopen', unavailable)
    code = 404
    baseline.pypi_releases.cache_clear()
    try:
        assert baseline.pypi_releases() == {}
        baseline.pypi_releases.cache_clear()
        code = 503
        with pytest.raises(HTTPError):
            baseline.pypi_releases()
    finally:
        baseline.pypi_releases.cache_clear()


def test_unreleased_engine_label_is_in_published_status():
    from datetime import date
    from kyvvu_integration_tests.status import Result, render

    result = Result('host', 'framework', False, 'abc (unreleased)', {step: [] for step in (*range(1, 12), 14, 15, 16)})
    assert 'Checked against engine abc (unreleased).' in render([result], date.today())


def test_baseline_uses_the_engine_requirement_of_a_workspace_dependency(tmp_path, monkeypatch):
    from kyvvu_integration_tests import engine_baseline as baseline

    package = tmp_path / 'frameworks/host'
    dependency = tmp_path / 'frameworks/core'
    package.mkdir(parents=True)
    dependency.mkdir()
    (package / 'pyproject.toml').write_text('[project]\nname="host"\ndependencies=["core>=1,<2"]\n')
    (dependency / 'pyproject.toml').write_text(
        '[project]\nname="core"\ndependencies=["kyvvu-engine>=2,<2.2"]\n')
    monkeypatch.setattr(baseline, 'pypi_releases', lambda: {'2.1': [{}], '2.4': [{}]})
    commands = []
    monkeypatch.setattr(baseline.subprocess, 'run', lambda command, **kwargs: commands.append(command))
    assert baseline.install_baseline(tmp_path, package) == '2.1'
    assert 'kyvvu-engine==2.1' in commands[-1]
