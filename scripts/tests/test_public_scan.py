"""The temporary engine source exception never permits private issue links."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCAN = ROOT / 'scripts/scan-public-content.py'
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


@pytest.mark.parametrize('content', [
    'Regression: #' + '1336',
    'PKCS' + '#' + '1336',
    'Read the private platform ' + 'repository',
    'From the Kyvvu platform ' + 'repository',
    'Kyvvu/' + 'platform' + '#' + '1336',
    'https://github.com/Kyvvu/' + 'platform/issues/1336',
    'https://github.com/Kyvvu/' + 'platform/pull/1336',
    'https://github.com/Kyvvu/kyvvu-integrations' + '/pull/27',
    'Kyvvu/kyvvu-integrations' + '#' + '27',
    'See https://github.com/third-party/project/issues/42 and #' + '1336',
    'See https://github.com/third-party/project/issues/42#issuecomment-1 and #' + '1336',
])
def test_scan_rejects_unresolvable_tracker_references(tmp_path, content):
    (tmp_path / 'README.md').write_text(content)
    result = subprocess.run([sys.executable, SCAN, tmp_path], capture_output=True, text=True, check=False)
    assert result.returncode == 1, result.stderr
    assert 'README.md:1:' in result.stdout


@pytest.mark.parametrize('content', [
    'https://github.com/python/cpython/issues/123',
    'https://github.com/python/cpython/pull/123',
    'https://github.com/Kyvvu/kyvvu-engine/issues/123',
    'HTML entity: &#124; and colour: #123abc',
    'PKCS' + '#' + '12 credential bundles',
])
def test_scan_accepts_resolvable_links_and_non_tracker_numbers(tmp_path, content):
    (tmp_path / 'README.md').write_text(content)
    result = subprocess.run([sys.executable, SCAN, tmp_path], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_current_public_tree_is_clean():
    result = subprocess.run([sys.executable, SCAN, ROOT], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_locked_engine_source_exception_is_exact():
    pin = 'a' * 40
    url = 'https://github.com/Kyvvu/' + 'platform'
    source = url + '?subdirectory=kyvvu-engine&rev=' + pin
    for value in (source, source + '#' + pin):
        row = 'source = { git = "' + value + '" }'
        assert url not in scan.engine_source_line(row, Path('uv.lock'), pin)
        assert scan.engine_source_line(row, Path('nested/uv.lock'), pin) == row
        assert scan.engine_source_line(row, Path('uv.lock'), 'b' * 40) == row
        issue = url + '/pull/1'
        assert issue in scan.engine_source_line(row + ' # ' + issue, Path('uv.lock'), pin)
