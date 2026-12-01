"""Socket fixtures keep a short path even when large test data lives elsewhere."""

import socket
import tempfile
from pathlib import Path


def test_package_test_basetemp_ignores_long_tmpdir(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import package_checks

    long_root = tmp_path / ("long" * 30)
    long_root.mkdir()
    monkeypatch.setenv("TMPDIR", str(long_root))
    monkeypatch.setattr(tempfile, "tempdir", None)
    calls = []

    def run(command, *, check):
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
