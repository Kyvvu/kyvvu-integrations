"""Independent publication fails closed before touching an index."""
import copy
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), ROOT / 'scripts' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('ref,actor,enabled,rehearsal,error', [
    ('refs/tags/sdk-v2.0.0', 'vadim', 'true', False, 'main'),
    ('refs/heads/main', 'writer', 'true', False, 'approver'),
    ('refs/heads/main', 'vadim', '', False, 'enabled'),
    ('refs/heads/main', 'writer', '', True, 'approver'),
    ('refs/heads/other', 'vadim', '', True, 'main'),
    ('refs/heads/main', 'vadim', '', True, 'enabled'),
    ('refs/heads/main', 'vadim', 'false', True, 'enabled'),
])
def test_promotion_gate_refuses(ref, actor, enabled, rehearsal, error):
    with pytest.raises(ValueError, match=error):
        load('promote-release').authorize(ref, actor, 'vadim MKaptein', enabled, rehearsal)


@pytest.mark.parametrize('rehearsal,enabled', [(False, 'true'), (True, 'true')])
def test_promotion_gate_accepts_exact_approver(rehearsal, enabled):
    load('promote-release').authorize('refs/heads/main', 'vadim', 'vadim MKaptein', enabled, rehearsal)


@pytest.mark.parametrize('tag', ['unknown-v2.0.0', 'sdk-2.0.0', '../sdk-v2.0.0', 'sdk-v', 'engine-v2.0.0'])
def test_tag_refusals(tag):
    with pytest.raises(ValueError, match='tag'):
        load('promote-release').parse_tag(tag, {'sdk': {}})


def test_hyphenated_prefix_and_rehearsal_registration():
    promote = load('promote-release')
    assert promote.parse_tag('pydantic-ai-v2.0.0', {'pydantic-ai': {}}) == ('pydantic-ai', '2.0.0')
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    assert 'pydantic-ai' not in publishers
    assert promote.parse_tag('rehearsal-v0.0.1', publishers) == ('rehearsal', '0.0.1')


def record():
    return {'schema': 1, 'distribution': 'kyvvu', 'version': '2.0.0', 'tag': 'sdk-v2.0.0',
            'commit': 'a' * 40, 'workflow': '.github/workflows/publish.yml', 'run_id': 123,
            'files': {'kyvvu-2.0.0-py3-none-any.whl': 'b' * 64, 'kyvvu-2.0.0.tar.gz': 'c' * 64}}


def run(workflow='publish', event='push'):
    return {'id': 123, 'repository': {'full_name': 'Kyvvu/kyvvu-integrations'},
            'path': f'.github/workflows/{workflow}.yml', 'event': event, 'head_sha': 'a' * 40,
            'head_branch': 'main', 'status': 'completed', 'conclusion': 'success'}


def test_valid_record_and_run():
    load('promote-release').validate_record(record(), {'immutable': True, 'draft': False, 'tag_name': 'sdk-v2.0.0'},
                                           run(), 'kyvvu', '2.0.0', 'sdk-v2.0.0', 'a' * 40)


@pytest.mark.parametrize('field,value', [
    ('schema', 2), ('distribution', 'kyvvu-acs'), ('version', '2.0.1'), ('tag', 'sdk-v2.0.1'),
    ('commit', 'b' * 40), ('workflow', '.github/workflows/other.yml'), ('run_id', 124),
    ('files', {}), ('files', {'../evil.whl': 'b' * 64}),
    ('files', {'kyvvu.whl': 'no', 'kyvvu.tar.gz': 'c' * 64}),
])
def test_record_identity_refusals(field, value):
    data = record()
    data[field] = value
    with pytest.raises(ValueError):
        load('promote-release').validate_record(data, {'immutable': True, 'draft': False, 'tag_name': 'sdk-v2.0.0'},
                                               run(), 'kyvvu', '2.0.0', 'sdk-v2.0.0', 'a' * 40)


@pytest.mark.parametrize('field,value', [('immutable', False), ('draft', True), ('tag_name', 'sdk-v2.0.1')])
def test_release_must_be_immutable_published_and_bound(field, value):
    release = {'immutable': True, 'draft': False, 'tag_name': 'sdk-v2.0.0'}
    release[field] = value
    with pytest.raises(ValueError):
        load('promote-release').validate_record(record(), release, run(), 'kyvvu', '2.0.0', 'sdk-v2.0.0', 'a' * 40)


@pytest.mark.parametrize('field,value', [
    ('repository', {'full_name': 'other/repo'}), ('path', '.github/workflows/other.yml'),
    ('event', 'workflow_dispatch'), ('head_sha', 'b' * 40), ('conclusion', 'failure'), ('status', 'in_progress'),
])
def test_run_binding_refusals(field, value):
    data = run()
    data[field] = value
    with pytest.raises(ValueError):
        load('promote-release').validate_run(data, 'publish', 'a' * 40)


def test_ci_requires_push_main_exact_commit():
    promote = load('promote-release')
    promote.validate_run(run('ci'), 'ci', 'a' * 40)
    data = run('ci')
    data['head_branch'] = 'feature'
    with pytest.raises(ValueError):
        promote.validate_run(data, 'ci', 'a' * 40)


@pytest.mark.parametrize('existing,prior,action', [
    (None, None, 'create'), ({'draft': True}, None, 'recreate'),
    ({'draft': False}, b'same', 'accept'),
])
def test_record_step_idempotence(existing, prior, action):
    assert load('record-release').record_action(existing, prior, b'same') == action


@pytest.mark.parametrize('prior', [None, b'different', b'{"run_id":124}'])
def test_record_step_burnt_tag(prior):
    with pytest.raises(ValueError, match='burnt'):
        load('record-release').record_action({'draft': False}, prior, b'same')


def test_record_hashes_same_build_artifact(tmp_path):
    data = record()
    for filename in data['files']:
        (tmp_path / filename).write_bytes(filename.encode())
    built = load('record-release').make_record('kyvvu', '2.0.0', 'sdk-v2.0.0', 'a' * 40, 123, tmp_path)
    assert built == {**data, 'files': {name: hashlib.sha256(name.encode()).hexdigest() for name in data['files']}}


@pytest.mark.parametrize('rehearsal,prefix,index', [(False, 'sdk', 'pypi'), (True, 'rehearsal', 'testpypi')])
def test_rehearsal_routing(rehearsal, prefix, index):
    promote = load('promote-release')
    assert promote.target_index(prefix, rehearsal) == index
    with pytest.raises(ValueError):
        promote.target_index(prefix, not rehearsal)


@pytest.mark.parametrize('change', ['mismatch', 'extra', 'missing', 'duplicate', 'download'])
def test_exact_inventory_refuses_changed_files(tmp_path, change):
    reuse = load('reuse-publication')
    content = b'archive'
    name = 'kyvvu-2.0.0.tar.gz'
    expected = {name: hashlib.sha256(content).hexdigest()}
    files = [{'filename': name, 'digests': {'sha256': expected[name]},
              'url': 'https://test-files.pythonhosted.org/' + name}]
    if change == 'mismatch':
        files[0]['digests']['sha256'] = '0' * 64
    if change == 'extra':
        files.append({**files[0], 'filename': 'extra.tar.gz'})
    if change == 'missing':
        files.clear()
    if change == 'duplicate':
        files.append(copy.deepcopy(files[0]))
    def read(url):
        return json.dumps({'urls': files}).encode() if url.endswith('/json') else (
            b'corrupt' if change == 'download' else content)
    with pytest.raises(ValueError, match='inventory|hash'):
        reuse.download_inventory('kyvvu', '2.0.0', 'a' * 40, expected, tmp_path, read=read)


def test_rehearsal_is_stdlib_only_and_outside_normal_workspace_and_catalogue():
    import tomllib
    config = tomllib.loads((ROOT / 'rehearsal/pyproject.toml').read_text())
    assert config['project']['name'] == 'kyvvu-release-rehearsal'
    assert not config['project'].get('dependencies')
    assert not list((ROOT / 'rehearsal').glob('integration.yaml'))
    assert (ROOT / 'rehearsal/_build_backend.py').read_bytes() == (ROOT / 'scripts/build_backend.py').read_bytes()
    workspace = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert not any((ROOT / 'rehearsal/pyproject.toml') in ROOT.glob(pattern + '/pyproject.toml')
                   for pattern in workspace['tool']['uv']['workspace']['members'])


def fake_git(*args):
    if args[0] == 'ls-tree':
        return 'frameworks/kyvvu-decorator/pyproject.toml'
    if args[0] == 'show':
        return ('[project]\nname="kyvvu"\nversion="2.0.0"\n'
                '[tool.setuptools.packages.find]\ninclude=["kyvvu"]\n')
    if args[0] == 'rev-parse':
        return 'a' * 40
    return ''


def test_tag_project_version_and_ancestry_are_checked(tmp_path):
    promote = load('promote-release')
    with pytest.raises(ValueError, match='version'):
        promote.project_identity('sdk-v2.0.1', 'a' * 40, read_git=fake_git)
    calls = []
    def git(*args):
        calls.append(args)
        if args[0] == 'merge-base':
            raise ValueError('not ancestor')
        return fake_git(*args)
    with pytest.raises(ValueError, match='ancestor'):
        promote.execute('sdk-v2.0.0', False, None, read_git=git, destination=tmp_path)
    assert calls == [('rev-parse', 'refs/tags/sdk-v2.0.0^{commit}'),
                     ('merge-base', '--is-ancestor', 'a' * 40, 'origin/main')]


def _wheel(tmp_path, metadata):
    import zipfile
    wheel = tmp_path / 'kyvvu_x-2.0.1-py3-none-any.whl'
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr('kyvvu_x-2.0.1.dist-info/METADATA', 'Metadata-Version: 2.4\nName: kyvvu-x\n' + metadata)
    return wheel


@pytest.mark.parametrize('metadata,python', [
    # crewai-v2.0.1, 2026-12-14: the runner's python3 became 3.14, which kyvvu-crewai excludes.
    ('Requires-Python: <3.14,>=3.11\n', '<3.14,>=3.11'),
    ('Requires-Python: >=3.11\n', '>=3.11'),
    ('', None),
])
def test_clean_room_interpreter_satisfies_the_wheels_requires_python(tmp_path, monkeypatch, metadata, python):
    promote = load('promote-release')
    calls = []
    monkeypatch.setattr(promote.subprocess, 'run', lambda command, **kw: calls.append(command))
    promote.clean_room(_wheel(tmp_path, metadata), 'kyvvu_x', 'pypi')
    create = calls[0]
    assert create[:4] == ['uv', 'venv', '--seed', '--no-config'] and create[-1].endswith('/venv')
    assert (create[create.index('--python') + 1] if '--python' in create else None) == python


@pytest.mark.parametrize('rehearsal', [False, True])
def test_clean_room_uses_local_wheel_and_only_target_index(tmp_path, monkeypatch, rehearsal):
    promote = load('promote-release')
    calls = []
    monkeypatch.setenv('PIP_EXTRA_INDEX_URL', 'https://untrusted.invalid/simple')
    monkeypatch.setenv('PYTHONPATH', '/untrusted')
    for secret in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_ID_TOKEN_REQUEST_TOKEN', 'ACTIONS_RUNTIME_TOKEN',
                   'UV_PUBLISH_TOKEN', 'AWS_SECRET_ACCESS_KEY'):
        monkeypatch.setenv(secret, 'secret-value')
    monkeypatch.setattr(promote.subprocess, 'run', lambda command, **kw: calls.append((command, kw)))
    wheel = _wheel(tmp_path, 'Requires-Python: >=3.11\n')
    promote.clean_room(wheel, 'kyvvu', 'testpypi' if rehearsal else 'pypi')
    install, smoke = calls[1:]
    url = 'https://test.pypi.org/simple' if rehearsal else 'https://pypi.org/simple'
    assert install[0][-3:] == [str(wheel), '--index-url', url]
    assert '--isolated' in install[0] and '--no-cache-dir' in install[0]
    assert 'PIP_EXTRA_INDEX_URL' not in install[1]['env'] and 'PYTHONPATH' not in install[1]['env']
    for step in (install, smoke):
        # Package build hooks and import-time code must not see any credential.
        assert 'secret-value' not in step[1]['env'].values()
        assert set(step[1]['env']) <= {'PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'PIP_CONFIG_FILE',
                                       'PIP_NO_INPUT', 'PIP_DISABLE_PIP_VERSION_CHECK'}
    assert smoke[0][-3:] == ['-I', '-c', 'import kyvvu']


def test_rehearsal_boundary_has_no_integration_dependencies():
    # The boundary guard must allow the dedicated test package without widening
    # the allowed Kyvvu dependency graph for integrations.
    import test_package_boundaries
    test_package_boundaries.test_package_boundaries()


@pytest.mark.parametrize('state', ['absent', 'draft', 'same', 'different'])
def test_record_recovery_performs_only_allowed_transitions(tmp_path, monkeypatch, state):
    recorder = load('record-release')
    calls = []
    class GitHub:
        def release(self, tag):
            return None if state == 'absent' else {'id': 42, 'draft': state == 'draft'}
        def record(self, release):
            return b'same' if state == 'same' else b'other-run'
        def request(self, path, method='GET', data=None):
            calls.append((path, method, data))
            return {'id': 43}
    monkeypatch.setattr(recorder.subprocess, 'run', lambda command, **kw: calls.append(('upload', command)))
    if state == 'different':
        with pytest.raises(ValueError, match='burnt'):
            recorder.publish_record('sdk-v2.0.0', b'same', GitHub(), tmp_path / 'release-record.json')
        assert calls == []
        return
    recorder.publish_record('sdk-v2.0.0', b'same', GitHub(), tmp_path / 'release-record.json')
    if state == 'same':
        assert calls == []
        return
    if state == 'draft':
        assert calls.pop(0) == ('releases/42', 'DELETE', None)
    assert calls[0] == ('releases', 'POST', {'tag_name': 'sdk-v2.0.0', 'name': 'sdk-v2.0.0', 'draft': True})
    assert calls[1][0] == 'upload'
    assert (tmp_path / 'release-record.json').read_bytes() == b'same'
    assert calls[2] == ('releases/43', 'PATCH', {'draft': False})


@pytest.mark.parametrize('lag', [0, 2])
@pytest.mark.parametrize('rehearsal', [False, True])
def test_promotion_consumes_record_without_rebuild_and_verifies_after_upload(tmp_path, rehearsal, monkeypatch, lag):
    promote = load('promote-release')
    # promote.yml sets UV_PUBLISH_TOKEN to '' outside a rehearsal; uv reads that as credentials,
    # which Trusted Publishing refuses (templates-v1.3.1, 2026-12-14).
    monkeypatch.setenv('UV_PUBLISH_TOKEN', 'rehearsal-token' if rehearsal else '')
    prefix, name, module = ('rehearsal', 'kyvvu-release-rehearsal', 'kyvvu_release_rehearsal') if rehearsal else (
        'sdk', 'kyvvu', 'kyvvu')
    tag = prefix + '-v2.0.0'
    data = {**record(), 'distribution': name, 'tag': tag}
    calls = []
    class GitHub:
        def request(self, path):
            calls.append(('api', path))
            return {'workflow_runs': [run('ci')]} if path.startswith('actions/workflows') else run()
        def release(self, tag):
            return {'immutable': True, 'draft': False, 'tag_name': tag}
        def record(self, release):
            return json.dumps(data).encode()
    def git(*args):
        if args[0] == 'show':
            return ('[project]\nname="' + name + '"\nversion="2.0.0"\n'
                    '[tool.setuptools.packages.find]\ninclude=["' + module + '"]\n')
        return fake_git(*args)
    misses = [lag]
    def inventory(distribution, version, commit, files, destination, *, index):
        assert distribution == name and files == data['files'] and commit == 'a' * 40
        if any(call[0] == 'publish' for call in calls) and misses[0]:
            # The index's JSON API shows an upload seconds after it succeeded (sdk-v2.0.1, 2026-12-14).
            misses[0] -= 1
            raise ValueError('Index inventory differs from frozen candidate')
        calls.append(('inventory', index))
        for filename in files:
            (destination / filename).touch()
    pauses = []
    promote.execute(tag, rehearsal, GitHub(), read_git=git, inventory=inventory, pause=pauses.append,
                    install=lambda wheel, module, index: calls.append(('install', index)),
                    run_command=lambda command, **kw: calls.append(('publish', command, kw.get('env'))),
                    destination=tmp_path)
    actions = [item for item in calls if item[0] != 'api']
    target = 'testpypi' if rehearsal else 'pypi'
    assert [a[0] for a in actions] == ['inventory', 'install', 'publish', 'inventory']
    assert actions[0] == ('inventory', 'testpypi') and actions[1] == ('install', target)
    assert actions[-1] == ('inventory', target)
    command = actions[2][1]
    assert '--check-url' in command and '--skip-existing' not in command
    assert ('--publish-url' in command) == rehearsal
    # PyPI uses Trusted Publishing (OIDC, no stored token); the TestPyPI rehearsal keeps its token.
    mode = command[command.index('--trusted-publishing') + 1]
    assert mode == ('never' if rehearsal else 'always')
    environment = actions[2][2]
    assert environment is not None and environment['PATH'] == os.environ['PATH']
    if rehearsal:
        assert environment['UV_PUBLISH_TOKEN'] == 'rehearsal-token'
    else:
        assert not {'UV_PUBLISH_TOKEN', 'UV_PUBLISH_USERNAME', 'UV_PUBLISH_PASSWORD'} & set(environment)
    assert set(command[-2:]) == {str(tmp_path / filename) for filename in data['files']}
    assert len(pauses) == lag


def test_promotion_still_refuses_an_inventory_the_index_never_shows(tmp_path):
    promote = load('promote-release')
    calls = []
    def check():
        calls.append(1)
        raise ValueError('Index inventory differs from frozen candidate')
    with pytest.raises(ValueError, match='Index inventory differs'):
        promote.await_inventory(check, attempts=4, pause=lambda seconds: None)
    assert len(calls) == 4


def test_ci_failure_stops_before_reading_record_or_touching_index(tmp_path):
    promote = load('promote-release')
    class GitHub:
        def request(self, path):
            return {'workflow_runs': [{**run('ci'), 'conclusion': 'failure'}]}
    with pytest.raises(ValueError, match='No successful ci'):
        promote.execute('sdk-v2.0.0', False, GitHub(), read_git=fake_git, destination=tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('reason', ['bad_version', 'bad_commit', 'bad_tag', 'unknown_prefix'])
def test_build_refuses_drift_before_build(monkeypatch, reason):
    build = load('build-release')
    monkeypatch.setenv('TAG', 'unknown-v2.0.0' if reason == 'unknown_prefix' else 'sdk-v2.0.1' if reason == 'bad_version'
                       else 'sdk-v2.0.0')
    monkeypatch.setenv('COMMIT', 'b' * 40 if reason == 'bad_commit' else 'a' * 40)
    def git(*args):
        if args == ('rev-parse', 'HEAD'):
            return 'a' * 40
        if args[0] == 'rev-parse':
            return 'b' * 40 if reason == 'bad_tag' else 'a' * 40
        return fake_git(*args)
    monkeypatch.setattr(build, 'git', git)
    monkeypatch.setattr(build, 'project_identity', lambda tag, commit: load('promote-release').project_identity(
        tag, commit, read_git=git))
    monkeypatch.setattr(build.subprocess, 'run', lambda *args, **kw: pytest.fail('must refuse before build'))
    with pytest.raises(ValueError):
        build.main()


def test_rehearsal_sdist_builds_wheel_with_provenance_and_imports(tmp_path):
    import os
    import shutil
    import subprocess
    import tarfile
    import zipfile

    source = tmp_path / 'rehearsal'
    shutil.copytree(ROOT / 'rehearsal', source, ignore=shutil.ignore_patterns('*.egg-info', '__pycache__', 'build'))
    (source / 'kyvvu_release_rehearsal/_build_info.json').write_text(json.dumps({
        'commit': 'a' * 40, 'versions': {'ENGINE_VERSION': '2.0.0', 'SDK_VERSION': '2.0.0'}}))
    destination = tmp_path / 'dist'
    built = subprocess.run([os.environ.get('UV', 'uv'), 'build', str(source), '-o', str(destination)],
                           capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    wheel, = destination.glob('*.whl')
    sdist, = destination.glob('*.tar.gz')
    with tarfile.open(sdist) as archive:
        assert any(path.endswith('/_build_backend.py') for path in archive.getnames())
    with zipfile.ZipFile(wheel) as archive:
        info = json.loads(archive.read('kyvvu_release_rehearsal/_build_info.json'))
        assert info['commit'] == 'a' * 40
        metadata = archive.read('kyvvu_release_rehearsal-0.0.1.dist-info/METADATA').decode()
        assert 'Requires-Dist:' not in metadata
    load('promote-release').clean_room(wheel, 'kyvvu_release_rehearsal', 'testpypi')


def test_record_recovery_finds_draft_when_tag_endpoint_returns_404(monkeypatch):
    import urllib.error
    from release_support import GitHub
    github = GitHub()
    draft = {'id': 42, 'draft': True, 'tag_name': 'sdk-v2.0.0'}
    calls = []
    def request(path, *args, **kw):
        calls.append(path)
        if path.startswith('releases/tags/'):
            raise urllib.error.HTTPError(path, 404, 'Not Found', {}, None)
        return [draft]
    monkeypatch.setattr(github, 'request', request)
    assert github.release('sdk-v2.0.0') == draft
    assert calls[-1] == 'releases?per_page=100&page=1'


def test_release_transport_sends_json_and_does_not_log_credentials(monkeypatch, capsys):
    import release_support
    monkeypatch.setenv('GH_TOKEN', 'never-log-this-token')
    requests = []
    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def read(self):
            return b'{"id":42}'
    def open_url(request, **kw):
        requests.append(request)
        return Response()
    monkeypatch.setattr(release_support.urllib.request, 'urlopen', open_url)
    assert release_support.GitHub().request('releases', 'POST', {'draft': True}) == {'id': 42}
    assert requests[0].get_header('Content-type') == 'application/json'
    assert json.loads(requests[0].data) == {'draft': True}
    captured = capsys.readouterr()
    assert 'never-log-this-token' not in captured.out + captured.err


def test_build_selects_standalone_rehearsal_instead_of_workspace_package(monkeypatch, tmp_path):
    build = load('build-release')
    monkeypatch.setenv('TAG', 'rehearsal-v0.0.1')
    monkeypatch.setenv('COMMIT', 'a' * 40)
    monkeypatch.setattr(build, 'git', lambda *args: 'a' * 40)
    monkeypatch.setattr(build, 'project_identity', lambda *args: {
        'distribution': 'kyvvu-release-rehearsal', 'version': '0.0.1', 'path': 'rehearsal'})
    monkeypatch.setattr(sys, 'argv', ['build-release.py'])
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(build.subprocess, 'run', lambda command, **kw: calls.append(command))
    build.main()
    assert calls[0] == ['python3', 'scripts/prepare-workspace.py']
    assert calls[1][-4:] == ['build', 'rehearsal', '-o', 'dist']
    assert '--package' not in calls[1]
