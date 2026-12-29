"""Socket fixtures keep a short path even when large test data lives elsewhere."""

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


def commands(package, *options):
    """Echo the uv commands without installing into this test run's environment."""
    script = Path(__file__).resolve().parents[1] / 'check-packages.py'
    output = subprocess.check_output(
        [sys.executable, script, '--package', package, *options],
        env={**os.environ, 'UV': '/bin/echo'}, text=True,
    )
    return output.splitlines()


@pytest.mark.parametrize('package', ['kyvvu-hermes', 'kyvvu-claude', 'kyvvu-langchain'])
def test_parallel_checks_install_xdist_and_keep_the_same_quality_gates(package):
    sync, lint, types, suite = commands(package, '--parallel')
    assert f'sync --package {package}' in sync and '--group test' in sync and '--locked' in sync
    assert 'ruff check .' in lint and 'mypy --strict' in types
    assert 'pytest tests/' in suite and '-n auto --dist worksteal' in suite
    assert '--basetemp=/tmp/k' in suite


def test_no_sync_keeps_floors_and_runs_examples_separately():
    lint, types, tests, examples = commands('kyvvu-acs', '--parallel', '--no-sync')
    assert all(line.startswith('run --no-sync ') for line in (lint, types, tests, examples))
    assert 'pytest tests/' in tests and 'pytest examples/' in examples
    assert '-n ' not in examples


def test_serial_checks_keep_stub_suites_and_local_defaults():
    *_, tests, stubs = commands('kyvvu-crewai', '--parallel')
    assert 'pytest tests/' in tests and 'pytest stub_tests/' in stubs
    assert '-n ' not in tests + stubs
    assert '-n ' not in commands('kyvvu-hermes')[-1]


def test_package_test_basetemp_ignores_long_tmpdir(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import package_checks

    long_root = tmp_path / ("long" * 30)
    long_root.mkdir()
    monkeypatch.setenv("TMPDIR", str(long_root))
    monkeypatch.setattr(tempfile, "tempdir", None)
    calls = []

    def run(command, *, check):
        assert '-n' not in command
        directory = Path(next(arg.split("=", 1)[1] for arg in command if arg.startswith("--basetemp=")))
        assert directory.is_dir()
        assert directory.parent == Path("/tmp")
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(directory / "socket"))
        calls.append(directory)
        assert check

    monkeypatch.setattr(package_checks.subprocess, "run", run)
    package_checks.run_tests(tmp_path)
    assert len(calls) == 1
    assert not calls[0].exists()
