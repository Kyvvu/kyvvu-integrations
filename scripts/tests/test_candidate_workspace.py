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
