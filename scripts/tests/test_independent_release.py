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
            'head_branch': 'main' if workflow == 'ci' else 'sdk-v2.0.0', 'status': 'completed', 'conclusion': 'success'}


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
        if args[0] == 'rev-parse' and args[1] == 'HEAD':
            return 'f' * 40
        if args[0] == 'merge-base':
            raise ValueError('not ancestor')
        return fake_git(*args)
    with pytest.raises(ValueError, match='ancestor'):
        promote.gather_promotion('sdk-v2.0.0', False, None, read_git=git, execution_main_sha='f' * 40)
    assert calls == [('rev-parse', 'HEAD'),
                     ('rev-parse', 'refs/tags/sdk-v2.0.0^{commit}'),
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
    assert all(options['check'] is True for _, options in calls)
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


def _promotion_github(data, name):
    class GitHub:
        def request(self, path):
            return {'workflow_runs': [run('ci')]} if path.startswith('actions/workflows') else {**run(), 'head_branch': data['tag']}
        def release(self, tag):
            return {'immutable': True, 'draft': False, 'tag_name': tag}
        def record(self, release):
            return json.dumps(data).encode()
    return GitHub()


def _promotion_git(name, module):
    def git(*args):
        if args[0] == 'show':
            return ('[project]\nname="' + name + '"\nversion="2.0.0"\n'
                    '[tool.setuptools.packages.find]\ninclude=["' + module + '"]\n')
        if args[0] == 'rev-parse' and args[1] == 'HEAD':
            return 'f' * 40
        return fake_git(*args)
    return git


def test_approval_digest_binds_exact_record_and_main_sha():
    promote = load('promote-release')
    packet = {
        'schema': 1, 'execution_main_sha': 'f' * 40, 'tag': 'sdk-v2.0.0', 'commit': 'a' * 40,
        'distribution': 'kyvvu', 'version': '2.0.0', 'files': record()['files'], 'build_run_id': 123, 'record_sha256': 'd' * 64,
        'target': 'pypi', 'rehearsal': False}
    digest = promote.approval_digest(packet)
    bad_files = dict(packet['files'])
    bad_files[next(iter(bad_files))] = '0' * 64
    assert promote.approval_digest({**packet, 'files': bad_files}) != digest
    assert promote.approval_digest({**packet, 'execution_main_sha': 'b' * 40}) != digest


@pytest.mark.parametrize('rehearsal', [False, True])
def test_preflight_emits_digest_matching_promotion_context(rehearsal, tmp_path, monkeypatch):
    promote = load('promote-release')
    prefix, name = ('rehearsal', 'kyvvu-release-rehearsal') if rehearsal else ('sdk', 'kyvvu')
    module = 'kyvvu_release_rehearsal' if rehearsal else 'kyvvu'
    tag = prefix + '-v2.0.0'
    data = {**record(), 'distribution': name, 'tag': tag}
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(tmp_path / 'summary.md'))
    monkeypatch.setenv('GITHUB_OUTPUT', str(tmp_path / 'output.txt'))
    digest = promote.preflight(tag, rehearsal, _promotion_github(data, name), read_git=_promotion_git(name, module),
                               execution_main_sha='f' * 40)
    assert digest in (tmp_path / 'summary.md').read_text()
    output = (tmp_path / 'output.txt').read_text()
    assert f'digest={digest}' in output
    assert 'matrix=' in output
    with pytest.raises(ValueError, match='Approval digest mismatch'):
        promote.verify_approval_digest(digest + '0', tag, rehearsal, _promotion_github(data, name),
                                       read_git=_promotion_git(name, module), execution_main_sha='f' * 40)


def test_smoke_prepare_downloads_testpypi_inventory_without_promote_privilege(tmp_path):
    promote = load('promote-release')
    data = record()
    git_fn = _promotion_git('kyvvu', 'kyvvu')
    digest = promote.preflight('sdk-v2.0.0', False, _promotion_github(data, 'kyvvu'), read_git=git_fn,
                                execution_main_sha='f' * 40)
    calls = []
    def inventory(distribution, version, commit, files, destination, *, index):
        calls.append(index)
        for filename in files:
            (destination / filename).write_bytes(filename.encode())
    promote.smoke_prepare(digest, 'sdk-v2.0.0', False, _promotion_github(data, 'kyvvu'), read_git=git_fn,
                          execution_main_sha='f' * 40, inventory=inventory, destination=tmp_path)
    assert calls == ['testpypi']
    assert list(tmp_path.iterdir())


@pytest.mark.parametrize('lag', [0, 2])
@pytest.mark.parametrize('rehearsal', [False, True])
def test_promotion_consumes_record_without_rebuild_and_verifies_after_upload(tmp_path, rehearsal, monkeypatch, lag):
    promote = load('promote-release')
    monkeypatch.setenv('GH_TOKEN', 'read-only')
    monkeypatch.setenv('GITHUB_TOKEN', 'read-only')
    # promote.yml sets UV_PUBLISH_TOKEN to '' outside a rehearsal; uv reads that as credentials,
    # which Trusted Publishing refuses (templates-v1.3.1, 2026-12-14).
    monkeypatch.setenv('UV_PUBLISH_TOKEN', 'rehearsal-token' if rehearsal else '')
    prefix, name, module = ('rehearsal', 'kyvvu-release-rehearsal', 'kyvvu_release_rehearsal') if rehearsal else (
        'sdk', 'kyvvu', 'kyvvu')
    tag = prefix + '-v2.0.0'
    data = {**record(), 'distribution': name, 'tag': tag}
    calls = []
    github = _promotion_github(data, name)
    base_request = github.request
    def github_request(path):
        calls.append(('api', path))
        return base_request(path)
    github.request = github_request
    def git(*args):
        calls.append(('git', args))
        return _promotion_git(name, module)(*args)
    digest = promote.preflight(tag, rehearsal, github, read_git=git, execution_main_sha='f' * 40)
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
    promote.execute(tag, rehearsal, github, digest=digest, read_git=git, inventory=inventory, pause=pauses.append,
                    run_command=lambda command, **kw: calls.append(('publish', command, kw.get('env'), kw['check'])),
                    destination=tmp_path, execution_main_sha='f' * 40)
    actions = [item for item in calls if item[0] not in {'api', 'git'}]
    target = 'testpypi' if rehearsal else 'pypi'
    assert [a[0] for a in actions] == ['inventory', 'publish', 'inventory']
    assert actions[0] == ('inventory', 'testpypi')
    assert actions[-1] == ('inventory', target)
    command = actions[1][1]
    assert actions[1][3] is True
    assert '--no-config' in command and '--check-url' in command and '--skip-existing' not in command
    assert ('--publish-url' in command) == rehearsal
    # PyPI uses Trusted Publishing (OIDC, no stored token); the TestPyPI rehearsal keeps its token.
    mode = command[command.index('--trusted-publishing') + 1]
    assert mode == ('never' if rehearsal else 'always')
    environment = actions[1][2]
    assert environment is not None and environment['PATH'] == os.environ['PATH']
    assert 'GH_TOKEN' not in environment and 'GITHUB_TOKEN' not in environment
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
    def git(*args):
        if args[0] == 'rev-parse' and args[1] == 'HEAD':
            return 'f' * 40
        return fake_git(*args)
    with pytest.raises(ValueError, match='No successful ci'):
        promote.preflight('sdk-v2.0.0', False, GitHub(), read_git=git, execution_main_sha='f' * 40)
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


@pytest.mark.parametrize('bad', ['tag', 'schema', 'duplicate', 'head', 'commit', 'source', 'extra', 'build-type'])
def test_release_packet_rejects_an_ambiguous_source(bad):
    promote = load('promote-release')
    data = record()
    github = _promotion_github(data, 'kyvvu')
    original_git = _promotion_git('kyvvu', 'kyvvu')

    def read_git(*args):
        if bad == 'source' and args == ('merge-base', '--is-ancestor', 'a' * 40, 'f' * 40):
            raise ValueError('Package is newer than the approved main commit')
        if bad == 'commit' and args[0] == 'rev-parse' and args[1] != 'HEAD':
            return 'non-sha'
        return original_git(*args)

    if bad == 'schema':
        data['schema'] = True
    if bad == 'extra':
        data['unexpected'] = True
    if bad == 'build-type':
        github.request = lambda path: ({'workflow_runs': [run('ci')]} if path.startswith('actions/workflows')
                                       else {**run(), 'id': 123.0})
    if bad == 'tag':
        github.request = lambda path: ({'workflow_runs': [run('ci')]} if path.startswith('actions/workflows')
                                       else {**run(), 'head_branch': 'other-v2.0.0'})
    if bad == 'duplicate':
        github.record = lambda _: b'{"version":"9.9.9",' + json.dumps(data).encode()[1:]
    with pytest.raises(ValueError):
        promote.preflight('sdk-v2.0.0', False, github, read_git=read_git,
                          execution_main_sha=('0' if bad == 'head' else 'f') * 40)


def test_different_record_bytes_or_missing_digest_stop_before_download_and_upload(tmp_path):
    promote = load('promote-release')
    data = record()
    github = _promotion_github(data, 'kyvvu')
    options = dict(read_git=_promotion_git('kyvvu', 'kyvvu'), execution_main_sha='f' * 40)
    digest = promote.preflight('sdk-v2.0.0', False, github, **options)
    github.record = lambda _: json.dumps(data, indent=2).encode()
    for expected in [digest, '']:
        with pytest.raises(ValueError, match='digest'):
            promote.execute('sdk-v2.0.0', False, github, **options, digest=expected, destination=tmp_path,
                            inventory=lambda *a, **k: pytest.fail('downloaded before validating digest'),
                            run_command=lambda *a, **k: pytest.fail('published'))
    assert not list(tmp_path.iterdir())


def test_preflight_command_requires_visible_packet(monkeypatch, tmp_path):
    promote = load('promote-release')
    monkeypatch.setenv('GITHUB_SHA', 'f' * 40)
    monkeypatch.setenv('GITHUB_REF', 'refs/heads/main')
    monkeypatch.delenv('GITHUB_STEP_SUMMARY', raising=False)
    monkeypatch.setenv('GITHUB_OUTPUT', str(tmp_path / 'output'))
    monkeypatch.setattr('sys.argv', ['promote-release.py', '--tag', 'sdk-v2.0.0', '--phase', 'preflight'])
    monkeypatch.setattr(promote, 'preflight', lambda *a, **k: pytest.fail('missing approval packet'))
    with pytest.raises(SystemExit, match='summary'):
        promote.main()


def test_isolated_installation_uses_exactly_one_wheel_and_never_authenticates(tmp_path):
    promote = load('promote-release')
    wheel = tmp_path / 'kyvvu-2.0.0-py3-none-any.whl'
    wheel.touch()
    calls = []

    def install(*args):
        calls.append(args)

    promote.smoke_install('sdk-v2.0.0', False, destination=tmp_path, read_git=fake_git, install=install)
    assert calls == [(wheel, 'kyvvu', 'pypi')]
    (tmp_path / 'another.whl').touch()
    with pytest.raises(ValueError):
        promote.smoke_install('sdk-v2.0.0', False, destination=tmp_path, read_git=fake_git, install=install)
    assert len(calls) == 1


@pytest.mark.parametrize('tag_spec,error', [
    ('sdk-v2.0.0,templates-v2.0.0', 'order'),
    ('sdk-v2.0.0,sdk-v2.1.0', 'Duplicate'),
    ('sdk-v2.0.0, unknown-v2.0.0', 'Invalid tag'),
    ('sdk-v2.0.0,rehearsal-v0.0.1', 'rehearsal'),
    ('templates-v2.0.0,', 'Invalid tag'),
])
def test_batch_tag_input_refusals(tag_spec, error):
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    with pytest.raises(ValueError, match=error):
        load('promote-release').parse_tags(tag_spec, publishers, rehearsal=False)


def test_batch_tag_input_accepts_documented_order():
    promote = load('promote-release')
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    tags = promote.parse_tags('templates-v2.0.0,sdk-v2.0.0,crewai-v2.0.0', publishers, rehearsal=False)
    assert tags == ['templates-v2.0.0', 'sdk-v2.0.0', 'crewai-v2.0.0']
    assert promote.parse_tags('sdk-v2.0.0', publishers, rehearsal=False) == ['sdk-v2.0.0']


def test_rehearsal_batch_is_single_tag_only():
    publishers = json.loads((ROOT / 'package-publishers.json').read_text())
    promote = load('promote-release')
    assert promote.parse_tags('rehearsal-v0.0.1', publishers, rehearsal=True) == ['rehearsal-v0.0.1']
    with pytest.raises(ValueError, match='single'):
        promote.parse_tags('rehearsal-v0.0.1,rehearsal-v0.0.2', publishers, rehearsal=True)


def _promotion_context(tag, distribution, execution_main_sha='f' * 40, rehearsal=False):
    return {
        'schema': 1,
        'execution_main_sha': execution_main_sha,
        'tag': tag,
        'commit': 'a' * 40,
        'distribution': distribution,
        'version': '2.0.0',
        'files': record()['files'],
        'record_sha256': hashlib.sha256(json.dumps(record()).encode()).hexdigest(),
        'build_run_id': 123,
        'target': 'testpypi' if rehearsal else 'pypi',
        'rehearsal': rehearsal,
    }


def _gather_batch(entries, execution_main_sha='f' * 40, rehearsal=False):
    def gather(tag, _rehearsal, _github, **kw):
        item = next(entry for entry in entries if entry['tag'] == tag)
        return _promotion_context(tag, item['distribution'], execution_main_sha=execution_main_sha, rehearsal=_rehearsal)
    return gather


def test_packet_digest_matches_single_item_approval_digest():
    promote = load('promote-release')
    packet = {
        'schema': 1, 'execution_main_sha': 'f' * 40, 'tag': 'sdk-v2.0.0', 'commit': 'a' * 40,
        'distribution': 'kyvvu', 'version': '2.0.0', 'files': record()['files'], 'build_run_id': 123,
        'record_sha256': 'd' * 64, 'target': 'pypi', 'rehearsal': False}
    assert promote.packet_digest('f' * 40, False, [packet]) == promote.approval_digest(packet)


def test_packet_digest_binds_every_item_in_order():
    promote = load('promote-release')
    base = record()
    entries = [
        {**base, 'tag': 'templates-v2.0.0', 'distribution': 'kyvvu-templates', 'record_sha256': '1' * 64},
        {**base, 'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu', 'record_sha256': '2' * 64},
    ]
    digest = promote.packet_digest('f' * 40, False, entries)
    reordered = [dict(reversed(item.items())) for item in entries]
    assert promote.packet_digest('f' * 40, False, reordered) == digest
    assert digest != promote.approval_digest(entries[0])
    shuffled = [entries[1], entries[0]]
    assert promote.packet_digest('f' * 40, False, shuffled) != digest


def test_preflight_emits_matrix_and_packet_digest(tmp_path, monkeypatch):
    promote = load('promote-release')
    items = [
        {'tag': 'templates-v2.0.0', 'distribution': 'kyvvu-templates'},
        {'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu'},
    ]
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(tmp_path / 'summary.md'))
    monkeypatch.setenv('GITHUB_OUTPUT', str(tmp_path / 'output.txt'))
    monkeypatch.setattr(promote, 'gather_promotion', _gather_batch(items))
    contexts = [_promotion_context(item['tag'], item['distribution']) for item in items]
    digest = promote.preflight('templates-v2.0.0,sdk-v2.0.0', False, None, execution_main_sha='f' * 40)
    output = (tmp_path / 'output.txt').read_text()
    assert f'digest={digest}\n' in output
    matrix = json.loads(next(line.split('=', 1)[1] for line in output.splitlines() if line.startswith('matrix=')))
    assert matrix == [{'tag': 'templates-v2.0.0', 'digest': promote.approval_digest(contexts[0])},
                      {'tag': 'sdk-v2.0.0', 'digest': promote.approval_digest(contexts[1])}]
    summary = (tmp_path / 'summary.md').read_text()
    assert digest in summary
    for item in contexts:
        for field in ('tag', 'execution_main_sha', 'commit', 'record_sha256', 'build_run_id', 'distribution'):
            assert str(item[field]) in summary
        for name, value in item['files'].items():
            assert name in summary and value in summary


def test_batch_execute_publishes_in_order_without_cross_upload(tmp_path, monkeypatch):
    promote = load('promote-release')
    monkeypatch.setenv('GH_TOKEN', 'read-only')
    items = [
        {'tag': 'templates-v2.0.0', 'distribution': 'kyvvu-templates'},
        {'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu'},
    ]
    monkeypatch.setattr(promote, 'gather_promotion', _gather_batch(items))
    contexts = [_promotion_context(item['tag'], item['distribution']) for item in items]
    digest = promote.packet_digest('f' * 40, False, contexts)
    calls = []
    def inventory(distribution, version, commit, files, destination, *, index):
        calls.append(('inventory', distribution, index))
        for filename in files:
            (destination / filename).write_bytes(filename.encode())
    promote.execute('templates-v2.0.0,sdk-v2.0.0', False, None, digest=digest,
                    inventory=inventory, pause=lambda s: None,
                    run_command=lambda command, **kw: calls.append(('publish', command[command.index('--check-url') + 1])),
                    destination=tmp_path / 'nested' / 'dist', execution_main_sha='f' * 40)
    inventories = [call for call in calls if call[0] == 'inventory']
    publishes = [call for call in calls if call[0] == 'publish']
    assert [item[1] for item in inventories[:2]] == ['kyvvu-templates', 'kyvvu']
    assert inventories[0][2] == inventories[1][2] == 'testpypi'
    assert len(publishes) == 2
    assert [item[1] for item in inventories[2:]] == ['kyvvu-templates', 'kyvvu']


def test_changed_batch_after_staging_prevents_every_publish(tmp_path, monkeypatch):
    promote = load('promote-release')
    items = [
        {'tag': 'templates-v2.0.0', 'distribution': 'kyvvu-templates'},
        {'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu'},
    ]
    contexts = [_promotion_context(item['tag'], item['distribution']) for item in items]
    digest = promote.packet_digest('f' * 40, False, contexts)
    passes = {'sdk': 0}
    def gather(tag, rehearsal, github, **kw):
        passes['sdk'] += tag == 'sdk-v2.0.0'
        context = _promotion_context(tag, next(i['distribution'] for i in items if i['tag'] == tag),
                                     execution_main_sha=kw['execution_main_sha'], rehearsal=rehearsal)
        if passes['sdk'] > 1 and tag == 'sdk-v2.0.0':
            return {**context, 'version': '9.9.9'}
        return context
    monkeypatch.setattr(promote, 'gather_promotion', gather)
    downloads = []
    def inventory(distribution, version, commit, files, destination, *, index):
        downloads.append(distribution)
        for filename in files:
            (destination / filename).write_bytes(filename.encode())
    with pytest.raises(ValueError, match='digest'):
        promote.execute('templates-v2.0.0,sdk-v2.0.0', False, None, digest=digest,
                        inventory=inventory,
                        run_command=lambda *a, **k: pytest.fail('publish'),
                        destination=tmp_path, execution_main_sha='f' * 40)
    assert downloads == ['kyvvu-templates', 'kyvvu']


@pytest.mark.parametrize('phase,digest', [
    ('preflight', '3' * 64), ('preflight', 'x'), ('promote', ''), ('promote', '3' * 64),
    ('promote', 'A' * 64), ('promote', '1' * 63),
])
def test_invalid_selector_never_emits_matrix_or_reaches_publisher(tmp_path, monkeypatch, phase, digest):
    promote = load('promote-release')
    monkeypatch.setattr(sys, 'argv', ['promote', '--phase', phase, '--tag', 'sdk-v2.0.0'])
    monkeypatch.setattr(promote, 'gather_promotion', _gather_batch([{'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu'}]))
    monkeypatch.setattr(promote, 'execute', lambda *a, **k: pytest.fail('must not publish'))
    for key, value in dict(GITHUB_REF='refs/heads/main', GITHUB_SHA='f' * 40, APPROVED_DIGEST=digest,
                           PREFLIGHT_DIGEST='1' * 64, GITHUB_OUTPUT=str(tmp_path / 'output'),
                           GITHUB_STEP_SUMMARY=str(tmp_path / 'summary'), TRIGGERING_ACTOR='alice',
                           RELEASE_APPROVERS='alice', PYPI_PUBLISH_ENABLED='true').items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match='digest'):
        promote.main()
    assert not (tmp_path / 'output').exists()


def test_last_inventory_failure_prevents_even_the_first_publisher(tmp_path, monkeypatch):
    promote = load('promote-release')
    items = [{'tag': 'templates-v2.0.0', 'distribution': 'kyvvu-templates'},
             {'tag': 'sdk-v2.0.0', 'distribution': 'kyvvu'}]
    monkeypatch.setattr(promote, 'gather_promotion', _gather_batch(items))
    digest = promote.preflight('templates-v2.0.0,sdk-v2.0.0', False, None, execution_main_sha='f' * 40)
    seen = []

    def inventory(distribution, version, commit, files, destination, *, index):
        seen.append((distribution, index))
        if distribution == 'kyvvu':
            raise ValueError('bad inventory')

    with pytest.raises(ValueError, match='bad inventory'):
        promote.execute('templates-v2.0.0,sdk-v2.0.0', False, None, digest=digest,
                        inventory=inventory, run_command=lambda *a, **k: pytest.fail('must not publish'),
                        destination=tmp_path, execution_main_sha='f' * 40)
    assert seen == [('kyvvu-templates', 'testpypi'), ('kyvvu', 'testpypi')]

@pytest.mark.parametrize('bad', ['none', 'array', 'wrong_id', 'zero_id'])
def test_release_record_refuses_ambiguous_shape_before_looking_up_build(bad):
    promote = load('promote-release')
    data = record()
    fake = _promotion_github(data, 'kyvvu')
    if bad == 'none':
        fake.release = lambda _: None
    if bad == 'array':
        fake.record = lambda _: b'[]'
    if bad in {'wrong_id', 'zero_id'}:
        data['run_id'] = True if bad == 'wrong_id' else 0
    fake.request = lambda _: pytest.fail('must not fetch a run without a valid id')
    with pytest.raises(ValueError):
        promote.load_record(fake, 'sdk-v2.0.0', 'kyvvu', '2.0.0', 'a' * 40)


def test_matching_push_on_second_page_of_ci_history():
    promote = load('promote-release')
    pages = []
    def request(path):
        pages.append(path)
        if path.endswith('page=1'):
            return {'workflow_runs': [dict(run('ci'), head_branch='other')] * 100}
        assert path.endswith('page=2')
        return {'workflow_runs': [run('ci')]}
    github = _promotion_github(record(), 'kyvvu')
    github.request = request
    promote.require_ci(github, 'a' * 40)
    assert len(pages) == 2


def test_cli_preview_smoke_and_approval_share_one_immutable_selector(tmp_path, monkeypatch):
    promote = load('promote-release')
    tag = 'sdk-v2.0.0'
    head = 'f' * 40
    calls = []
    monkeypatch.setattr(promote, 'gather_promotion', _gather_batch([{'tag': tag, 'distribution': 'kyvvu'}]))
    monkeypatch.setattr(promote, 'smoke_prepare', lambda digest, name, *a, **k: calls.append((name, digest)))
    monkeypatch.setattr(promote, 'smoke_install', lambda name, *a: calls.append((name, 'install')))
    monkeypatch.setattr(promote, 'execute', lambda name, *a, **k: calls.append((name, k['digest'], k['destination'])))
    for key, value in dict(GITHUB_REF='refs/heads/main', GITHUB_SHA=head, APPROVED_DIGEST='',
                           GITHUB_OUTPUT=str(tmp_path / 'output'), GITHUB_STEP_SUMMARY=str(tmp_path / 'summary'),
                           TRIGGERING_ACTOR='alice', RELEASE_APPROVERS='alice', PYPI_PUBLISH_ENABLED='true').items():
        monkeypatch.setenv(key, value)

    def cli(phase, *args):
        monkeypatch.setattr(sys, 'argv', ['promote', '--phase', phase, '--tag', tag, *args])
        promote.main()

    cli('preflight')
    outputs = dict(line.split('=', 1) for line in (tmp_path / 'output').read_text().splitlines())
    digest = outputs['digest']
    assert json.loads(outputs['matrix']) == [{'tag': tag, 'digest': digest}]
    with pytest.raises(SystemExit, match='digest'):
        cli('smoke')
    cli('smoke', '--digest', digest)
    cli('smoke-install')
    monkeypatch.setenv('PREFLIGHT_DIGEST', digest)
    with pytest.raises(ValueError, match='digest'):
        cli('promote')
    assert calls == [(tag, digest), (tag, 'install')]
    monkeypatch.setenv('APPROVED_DIGEST', digest)
    cli('preflight')
    cli('promote')
    assert len(calls) == 3 and calls[-1][:2] == (tag, digest)
    assert not calls[-1][2].exists()


def test_frozen_inventory_adapter_checks_the_requested_index(tmp_path):
    seen = []

    def empty(url):
        seen.append(url)
        return b'{"urls":[]}'

    with pytest.raises(ValueError, match='inventory'):
        load('promote-release').download_inventory('kyvvu', '2.0.0', 'a' * 40, record()['files'],
                                                   tmp_path, index='testpypi', read=empty)
    assert seen == ['https://test.pypi.org/pypi/kyvvu/2.0.0/json']
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('args', [[], ['--tag', 'sdk-v2.0.0'], ['--phase', 'promote']])
def test_missing_cli_selectors_are_usage_errors(monkeypatch, args):
    promote = load('promote-release')
    monkeypatch.setattr(sys, 'argv', ['promote', *args])
    with pytest.raises(SystemExit) as error:
        promote.main()
    assert error.value.code == 2


@pytest.mark.parametrize('ident', [True, 1.0, -1, 0, 1])
def test_build_and_record_identifiers_must_be_positive_integers(ident):
    promote = load('promote-release')
    tag = 'sdk-v2.0.0'
    data = dict(record(), run_id=ident)
    github = _promotion_github(data, 'kyvvu')
    github.request = lambda _: dict(run(), id=ident)
    if type(ident) is int and ident == 1:
        assert promote.load_record(github, tag, 'kyvvu', '2.0.0', 'a' * 40)[0] == data
        return
    with pytest.raises(ValueError):
        promote.validate_build(ident, dict(run(), id=ident), tag, 'a' * 40)


def test_missing_inventory_reader_refuses_publication(monkeypatch):
    promote = load('promote-release')
    from types import SimpleNamespace
    for spec in (None, SimpleNamespace(loader=None)):
        monkeypatch.setattr(promote.importlib.util, 'spec_from_file_location', lambda *_: spec)
        with pytest.raises(RuntimeError, match='reader'):
            promote.download_inventory()
