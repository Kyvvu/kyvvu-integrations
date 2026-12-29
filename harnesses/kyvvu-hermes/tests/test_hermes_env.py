"""Workers share each pinned host environment, including on an empty cache."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from tests import hermes_env


def test_distinct_hosts_build_concurrently_once_each(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    versions = ["1.0", "1.1"]
    monkeypatch.setattr(hermes_env, "HERMES_COMMITS", {"1.0": "a" * 40, "1.1": "b" * 40})
    monkeypatch.delenv(hermes_env.EXPLICIT, raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    starting = Barrier(2, timeout=5)
    builds = []

    def build(command: list[str], cwd: Path) -> None:
        if command[:2] == ["git", "init"]:
            builds.append(cwd)
            starting.wait()

    monkeypatch.setattr(hermes_env, "_run", build)
    with ThreadPoolExecutor(max_workers=4) as pool:
        first, second, repeated_first, repeated_second = pool.map(hermes_env.resolve_hermes_python, versions * 2)
    assert first != second
    assert (first, second) == (repeated_first, repeated_second)
    assert len(builds) == 2
