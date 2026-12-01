"""Reuse a tag publication's exact index bytes for a platform release dispatch."""
import hashlib
import io
import json
import os
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

package, version = os.environ['TAG'].split('-v', 1)
name = 'kyvvu' if package == 'sdk' else 'kyvvu-' + package
for attempt in range(60):
    try:
        with urllib.request.urlopen(f'https://pypi.org/pypi/{name}/{version}/json', timeout=30) as response:
            release = json.load(response)
        break
    except urllib.error.HTTPError as error:
        if error.code != 404 or attempt == 59:
            raise
        time.sleep(5)
else:
    raise SystemExit('Tag publication was not found')
files = release.get('urls', [])
if not any(item['filename'].endswith('.whl') for item in files):
    raise SystemExit('Tag publication has no wheel')
destination = Path('dist')
destination.mkdir(exist_ok=True)
for item in files:
    filename = item['filename']
    if Path(filename).name != filename or not item['url'].startswith('https://files.pythonhosted.org/'):
        raise SystemExit('Unsafe package file location')
    with urllib.request.urlopen(item['url'], timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != item['digests']['sha256']:
        raise SystemExit('Published package hash differs from index')
    if filename.endswith('.whl'):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            records = [path for path in archive.namelist() if path.endswith('/_build_info.json')]
            if len(records) != 1 or json.loads(archive.read(records[0]))['commit'] != os.environ['COMMIT']:
                raise SystemExit('Published wheel does not name this candidate commit')
    (destination / filename).write_bytes(content)
