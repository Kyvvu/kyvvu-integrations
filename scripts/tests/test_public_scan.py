"""The temporary engine source exception never permits private issue links."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('public_scan', ROOT / 'scripts/scan-public-content.py')
assert spec and spec.loader
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


def test_pinned_engine_source_is_the_only_exception():
    pin = 'a' * 40
    url = 'https://github.com/Kyvvu/' + 'platform'
    row = f'kyvvu-engine = {{ git = "{url}", subdirectory = "kyvvu-engine", rev = "{pin}" }}'
    assert url not in scan.engine_source_line(row, Path('pyproject.toml'), pin)
    assert scan.engine_source_line(row, Path('README.md'), pin) == row
    assert scan.engine_source_line(row, Path('pyproject.toml'), 'b' * 40) == row
    issue = url + '/issues/1'
    assert issue in scan.engine_source_line(row + ' # ' + issue, Path('pyproject.toml'), pin)
