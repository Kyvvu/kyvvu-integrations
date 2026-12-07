"""A failed candidate wheel check leaves the reviewed workspace unchanged."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_failed_candidate_sync_restores_manifest_and_lock(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('candidate_check', ROOT / 'scripts/test-integrations-release.py')
    assert spec and spec.loader
    candidate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(candidate)
    project = tmp_path / 'pyproject.toml'
    project.write_text('[tool.uv]\n')
    lock = tmp_path / 'uv.lock'
    lock.write_bytes(b'reviewed lock\n')
    original_project, original_lock = project.read_bytes(), lock.read_bytes()
    wheel = tmp_path / 'kyvvu_engine-2.0.0-py3-none-any.whl'
    wheel.touch()

    def fail_sync(root, *command):
        lock.write_bytes(b'candidate lock\n')
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(candidate, 'run', fail_sync)
    monkeypatch.setattr(sys, 'argv', ['candidate_check', str(tmp_path), str(wheel)])
    with pytest.raises(subprocess.CalledProcessError):
        candidate.main()
    assert project.read_bytes() == original_project
    assert lock.read_bytes() == original_lock


def test_candidate_populates_pinned_source_before_wheel_override(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'scripts'))
    spec = importlib.util.spec_from_file_location('candidate_with_corpus', ROOT / 'scripts/test-integrations-release.py')
    assert spec and spec.loader
    candidate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(candidate)
    project = tmp_path / 'pyproject.toml'
    project.write_text('[tool.uv]\n')
    lock = tmp_path / 'uv.lock'
    lock.write_bytes(b'reviewed lock\n')
    wheel = tmp_path / 'kyvvu_engine-2.1.0rc1-py3-none-any.whl'
    wheel.touch()
    package = tmp_path / 'frameworks/example'
    (package / 'tests').mkdir(parents=True)
    (package / 'pyproject.toml').write_text('[project]\nname = "example"\n')
    calls = []
    monkeypatch.setattr(candidate, 'run', lambda root, *command: calls.append((command, project.read_text())))
    monkeypatch.setattr(candidate, 'run_tests', lambda package: None)
    monkeypatch.setattr(sys, 'argv', ['candidate', str(tmp_path), str(wheel)])
    candidate.main()
    assert calls[0][0][-1] == '--locked'
    assert 'override-dependencies' not in calls[0][1]
    assert calls[1][0][-2:] == ('--no-sources-package', 'kyvvu-engine')
    assert 'override-dependencies' in calls[1][1]
    assert project.read_text() == '[tool.uv]\n'
    assert lock.read_bytes() == b'reviewed lock\n'
