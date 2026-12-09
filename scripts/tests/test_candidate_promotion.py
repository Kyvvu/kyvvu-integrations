"""G5 promotes frozen TestPyPI bytes, and tags never upload to PyPI."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def module():
    spec = importlib.util.spec_from_file_location('reuse_publication', ROOT / 'scripts/reuse-publication.py')
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_promotes_only_testpypi_bytes_and_checks_frozen_hashes(tmp_path):
    promote = module().promote
    content = b'same sdist bytes'
    filename = 'kyvvu_templates-2.0.0.tar.gz'
    digest = hashlib.sha256(content).hexdigest()
    urls = []
    def read(url):
        urls.append(url)
        if url.endswith('/json'):
            return json.dumps({'urls': [{'filename': filename, 'digests': {'sha256': digest},
                                         'url': 'https://test-files.pythonhosted.org/' + filename}]}).encode()
        return content
    promote('templates-v2.0.0', 'a' * 40, {filename: digest}, tmp_path, read=read)
    assert urls[0] == 'https://test.pypi.org/pypi/kyvvu-templates/2.0.0/json'
    assert (tmp_path / filename).read_bytes() == content
    with pytest.raises(ValueError, match='inventory|hash'):
        promote('templates-v2.0.0', 'a' * 40, {filename: '0' * 64}, tmp_path, read=read)
    with pytest.raises(ValueError, match='inventory'):
        promote('templates-v2.0.0', 'a' * 40, {}, tmp_path, read=read)
