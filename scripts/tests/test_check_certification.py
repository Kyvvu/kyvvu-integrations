"""Behavioral tests for scripts/check-certification.py."""
from __future__ import annotations

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/check-certification.py'
WORKFLOW = ROOT / '.github/workflows/certification.yml'
CONTRIBUTING = ROOT / 'CONTRIBUTING.md'
REPO = 'Kyvvu/kyvvu-integrations'
HEAD, BASE = 'a' * 40, 'b' * 40
OTHER_HEAD, OTHER_BASE = 'c' * 40, 'd' * 40
DELEG = 'Approved by the operator agent under the repository owner\u2019s delegation.'
CERT = 'frameworks/kyvvu-demo/integration.yaml'

def load() -> Any:
    spec = importlib.util.spec_from_file_location('certification', SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def sha(head: str = HEAD, base: str = BASE) -> str:
    return f'Reviewed head {head} against base {base}.'

def rev(body: Any, /, **kw: Any) -> dict[str, Any]:
    login = kw.pop('login', 'owner')
    row = {'id': 1, 'submitted_at': '2026-03-19T13:00:00Z', 'state': 'APPROVED',
           'user': {'login': login}, 'commit_id': HEAD, 'body': body}
    row.update(kw)
    return row

def init_repo(tmp: Path, owners: str = 'owners:\n  - MKaptein\n  - vadim-kyvvu\n', wt: str | None = None) -> tuple[Path, str]:
    repo = tmp / 'repo'
    path = repo / '.github/kyvvu-owners.yaml'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(owners, encoding='utf-8')

    def git(*a: str) -> str:
        return subprocess.run(
            ['git', '-C', str(repo), '-c', 'user.name=T', '-c', 'user.email=t@e.invalid', *a],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    git('init', '-q')
    git('add', '.github/kyvvu-owners.yaml')
    git('commit', '-qm', 'base')
    base_sha = git('rev-parse', 'HEAD')
    if wt is not None:
        path.write_text(wt, encoding='utf-8')
    return repo, base_sha

def pr(base: str, *, head: str = HEAD, n: int, author: str = 'contributor') -> dict[str, Any]:
    return {'head': {'sha': head, 'repo': {'full_name': 'contributor/kyvvu-integrations'}},
            'base': {'sha': base, 'repo': {'full_name': REPO}}, 'user': {'login': author}, 'changed_files': n}


def gh(state: dict[str, Any], path: str) -> Any:
    state.setdefault('calls', []).append(path)
    calls, endpoint = state['calls'], urlsplit(path).path
    q, pre = parse_qs(urlsplit(path).query), f"repos/{REPO}/pulls/{state['pr']}"
    after_rev = any('/reviews' in c for c in calls)
    n_pr = sum(1 for c in calls if urlsplit(c).path == pre)

    if endpoint == pre:
        if after_rev and state.get('pr_after_reviews'):
            return state['pr_after_reviews']
        if n_pr > 1 and state.get('pr_after_first'):
            return state['pr_after_first']
        return state['pr_body']
    if endpoint == f'{pre}/files':
        items = state['files']
        if after_rev and state.get('files_after_reviews') is not None:
            items = state['files_after_reviews']
        elif n_pr > 1 and state.get('files_after_first') is not None:
            items = state['files_after_first']
        page, per = int(q.get('page', ['1'])[0]), int(q.get('per_page', ['100'])[0])
        chunk = items if not isinstance(items, dict) else items.get(str(page), [])
        return chunk if isinstance(items, dict) else chunk[(page - 1) * per : (page - 1) * per + per]
    if endpoint == f'{pre}/reviews':
        items = state['reviews']
        page, per = int(q.get('page', ['1'])[0]), int(q.get('per_page', ['100'])[0])
        return items if isinstance(items, dict) else items[(page - 1) * per : (page - 1) * per + per]
    if '/contents/' in endpoint:
        repo, tail = endpoint.split('/contents/', 1)
        key = f"{repo.removeprefix('repos/')}:{q.get('ref', [''])[0]}:{unquote(tail)}"
        raw = state['contents'][key]
        if isinstance(raw, dict):
            return raw
        enc = base64.b64encode(raw.encode()).decode()
        return {'encoding': 'base64', 'content': enc}
    if endpoint.endswith('/certification-live.yml/runs'):
        return state['runs'].get(q.get('head_sha', [''])[0], {'workflow_runs': []})
    if '/actions/runs/' in endpoint and endpoint.endswith('/jobs'):
        return state['jobs'].get(endpoint.split('/actions/runs/')[1].split('/')[0], {'jobs': []})
    raise AssertionError(path)


def run(monkeypatch: pytest.MonkeyPatch, repo: Path, base_sha: str, /, **kw: Any) -> tuple[int, list[str]]:
    mod = load()
    files = kw.pop('files', [])
    head_sha = kw.pop('head', HEAD)
    event_head = kw.pop('event_head', None) or head_sha
    event_base = kw.pop('event_base', None) or base_sha
    st = {'pr': 17, 'pr_body': kw.pop('pr', None) or pr(base_sha, head=head_sha, n=len(files)),
          'files': files, 'reviews': kw.pop('reviews', []), 'contents': kw.pop('contents', {}),
          'runs': kw.pop('workflow_runs', {}), 'jobs': kw.pop('jobs', {}), 'calls': [], **kw}
    real = subprocess.check_output

    def out(cmd: list[str], *, text: bool = True, **k: Any) -> str:
        if cmd[:2] == ['gh', 'api']:
            return json.dumps(gh(st, cmd[2]))
        if cmd[0] == 'git':
            return real(cmd, text=text, **k)
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(mod.subprocess, 'check_output', out)
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), '--repo', REPO, '--pr', '17'])
    monkeypatch.setenv('CERTIFICATION_HEAD', event_head)
    monkeypatch.setenv('CERTIFICATION_BASE', event_base)
    monkeypatch.chdir(repo)
    try:
        mod.main()
        code = 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    return code, st['calls']


def meta(*, certified: Any, name: str = 'demo', kind: str = 'framework') -> str:
    return f'name: {name}\nkind: {kind}\ncertified: {certified}\n'


def flip_contents(base_sha: str) -> dict[str, str]:
    return {f'{REPO}:{base_sha}:{CERT}': meta(certified=False),
            f'contributor/kyvvu-integrations:{HEAD}:{CERT}': meta(certified=True)}


def live(ok: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    completed = dict(status='completed', conclusion='success')
    step = dict(completed, name='Observe real host enforcement', conclusion='success' if ok else 'skipped')
    job = dict(completed, name='live-host', run_id=99, head_sha=HEAD, run_attempt=2, steps=[step])
    workflow = dict(completed, id=99, run_attempt=2, head_sha=HEAD, event='workflow_dispatch',
                    repository={'full_name': REPO}, path='.github/workflows/certification-live.yml')
    return {HEAD: {'workflow_runs': [workflow]}}, {'99': {'jobs': [job]}}


@pytest.mark.parametrize('which,key,value', [
    ('run', 'event', 'pull_request'), ('run', 'path', '.github/workflows/other.yml'),
    ('run', 'repository', {'full_name': 'another/repo'}), ('run', 'run_attempt', True),
    ('run', 'status', 'waiting'), ('run', 'id', 0), ('job', 'run_id', 1),
    ('job', 'head_sha', OTHER_HEAD), ('job', 'run_attempt', 1), ('job', 'name', 'other'),
    ('job', 'status', 'queued'), ('job', 'conclusion', 'failure'), ('step', 'status', 'waiting'),
    ('step', 'name', 'other'), ('step', 'conclusion', 'skipped'),
])
def test_unrelated_or_incomplete_live_evidence(monkeypatch, which, key, value):
    checker = load()
    runs, jobs = live()
    job = jobs['99']['jobs'][0]
    target = {'run': runs[HEAD]['workflow_runs'][0], 'job': job, 'step': job['steps'][0]}[which]
    target[key] = value
    monkeypatch.setattr(checker, 'api', lambda path: jobs['99'] if path.endswith('/jobs') else runs[HEAD])
    assert not checker.live_host_verified(REPO, HEAD)


@pytest.mark.parametrize('reviews,owners,head,base,author,ok', [
    ([rev(sha(), commit_id=OTHER_HEAD)], {'owner'}, HEAD, BASE, 'c', False),
    ([rev(sha(OTHER_HEAD, BASE), commit_id=HEAD)], {'owner'}, HEAD, BASE, 'c', False),
    ([rev(f'{DELEG}\n\n{sha()}')], {'owner'}, HEAD, BASE, 'c', True),
    ([rev("Approved by the operator agent under the repository owner's delegation.\n\n" + sha())], {'owner'}, HEAD, BASE, 'c', False),
    ([rev(sha(), login='MKaptein')], {'MKaptein'}, HEAD, BASE, 'mkaptein', False),
    ([rev(sha(), login='mkaptein')], {'MKaptein'}, HEAD, BASE, 'c', True),
    ([rev(sha(), login='MKaptein', id=1), rev('n', login='mkaptein', state='COMMENTED', id=2)], {'MKaptein'}, HEAD, BASE, 'c', True),
    ([rev(sha(), login='MKaptein', id=1), rev('h', login='mkaptein', state='CHANGES_REQUESTED', id=2)], {'MKaptein'}, HEAD, BASE, 'c', False),
    ([rev(sha(), login='MKaptein', id=1), rev('x', login='MKaptein', state='APPROVED', id=2, commit_id=HEAD)],
     {'MKaptein'}, HEAD, BASE, 'c', False),
    ([rev(sha(HEAD, OTHER_BASE), id=7, submitted_at='2026-03-19T13:00:00Z')], {'owner'}, HEAD, OTHER_BASE, 'c', True),
    ([rev('later', id=3, state='CHANGES_REQUESTED', submitted_at='2026-03-19T13:00:01Z'),
      rev(sha(HEAD, OTHER_BASE), id=7, submitted_at='2026-03-19T13:00:00Z')], {'owner'}, HEAD, OTHER_BASE, 'c', False),
])
def test_approved(reviews, owners, head, base, author, ok: bool) -> None:
    assert load().approved(reviews, owners, head, base, author) is ok


@pytest.mark.parametrize('body', [f'{DELEG}\n{sha()}', f' {sha()}', f'{sha()} x', f'Reviewed head {HEAD.upper()} against base {BASE}.'])
def test_approved_bad_markers(body: str) -> None:
    assert not load().approved([rev(body)], {'owner'}, HEAD, BASE, 'c')


@pytest.mark.parametrize('bad', ['x', {'id': '1', 'user': {'login': 'o'}, 'state': 'APPROVED', 'body': sha(), 'commit_id': HEAD},
                                 {'id': 1, 'user': {'login': ''}, 'state': 'APPROVED', 'body': sha(), 'commit_id': HEAD},
                                 {'id': 1, 'user': {'login': 'o'}, 'state': 'APPROVED', 'body': sha(), 'commit_id': HEAD.upper()}])
def test_approved_bad_types(bad: Any) -> None:
    assert not load().approved([bad], {'owner'}, HEAD, BASE, 'c')


def test_api_pages_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = load()
    monkeypatch.setattr(mod, 'api', lambda _p: [{'n': i} for i in range(100)])
    with pytest.raises(SystemExit):
        mod.api_pages('x', ceiling=100)

def test_main_binding_stale_and_reread(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, base = init_repo(tmp_path)
    assert run(monkeypatch, repo, base, files=[])[0] == 0
    assert run(monkeypatch, repo, base, files=[])[1].count(f'repos/{REPO}/pulls/17') == 2
    assert run(monkeypatch, repo, base, files=[], event_head=OTHER_HEAD)[0] != 0
    assert run(monkeypatch, repo, base, files=[], event_base=OTHER_BASE)[0] != 0
    assert run(monkeypatch, repo, base, files=[{'filename': 'r.md', 'status': 'modified'}],
               pr_after_first=pr(base, head=OTHER_HEAD, n=1))[0] != 0
    kw = dict(files=[{'filename': CERT, 'status': 'modified'}], contents=flip_contents(base),
              reviews=[rev(sha(base=base), login='MKaptein', commit_id=HEAD)])
    assert run(monkeypatch, repo, base, **kw)[0] == 0
    assert run(monkeypatch, repo, base, pr_after_reviews=pr(base, head=OTHER_HEAD, n=1), **kw)[0] != 0


@pytest.mark.parametrize('cf,files', [(-1, []), (3001, []), (2, [{'filename': 'r.md', 'status': 'modified'}]),
                                      (2, [{'filename': 'r.md', 'status': 'modified'}] * 2)])
def test_main_changed_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cf: int, files: list[dict[str, Any]]) -> None:
    repo, base = init_repo(tmp_path)
    assert run(monkeypatch, repo, base, files=files, pr=pr(base, n=cf))[0] != 0


def test_main_base_git_owners(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, base = init_repo(tmp_path, owners='owners:\n  - MKaptein\n', wt='owners:\n  - attacker\n')
    f = [{'filename': CERT, 'status': 'modified'}]
    assert run(monkeypatch, repo, base, files=f, contents=flip_contents(base),
               reviews=[rev(sha(base=base), login='attacker', commit_id=HEAD)])[0] != 0
    for bad in ('owners: []\n', 'owners:\n  - null\n', 'owners:\n  - MKaptein\n  - 123\n', 'x\n'):
        r, b = init_repo(tmp_path / bad, owners=bad)
        assert run(monkeypatch, r, b, files=f, contents=flip_contents(b),
                   reviews=[rev(sha(base=b), login='MKaptein', commit_id=HEAD)])[0] != 0


@pytest.mark.parametrize('files,contents,pass_without_review', [
    ([{'status': 'renamed', 'previous_filename': 'frameworks/x/integration.yaml', 'filename': 'frameworks/x/i.bak'}],
     lambda b: {f'{REPO}:{b}:frameworks/x/integration.yaml': meta(certified=True)}, False),
    ([{'status': 'renamed', 'previous_filename': 'frameworks/x/integration.yaml', 'filename': 'n.txt'}],
     lambda b: {f'{REPO}:{b}:frameworks/x/integration.yaml': meta(certified=False)}, True),
    ([{'status': 'removed', 'filename': 'frameworks/x/integration.yaml'}],
     lambda b: {f'{REPO}:{b}:frameworks/x/integration.yaml': meta(certified=True)}, False),
    ([{'status': 'copied', 'previous_filename': 'frameworks/x/integration.yaml', 'filename': 'frameworks/y/integration.yaml'}],
     lambda b: {f'contributor/kyvvu-integrations:{HEAD}:frameworks/y/integration.yaml': meta(certified=True)}, False),
    ([{'status': 'renamed', 'previous_filename': 'drafts/x.yaml', 'filename': 'frameworks/x/integration.yaml'}],
     lambda b: {f'{REPO}:{b}:drafts/x.yaml': meta(certified=True),
                f'contributor/kyvvu-integrations:{HEAD}:frameworks/x/integration.yaml': meta(certified=True)}, False),
])
def test_main_file_ops(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files, contents, pass_without_review: bool) -> None:
    repo, base = init_repo(tmp_path)
    c = contents(base)
    code0 = run(monkeypatch, repo, base, files=files, contents=c, reviews=[])[0]
    assert (code0 == 0) is pass_without_review
    if not pass_without_review:
        ok = run(monkeypatch, repo, base, files=files, contents=c,
                 reviews=[rev(sha(base=base), login='MKaptein', commit_id=HEAD)])[0]
        assert ok == 0


def test_main_identity_and_benign_edit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, base = init_repo(tmp_path)
    p = 'frameworks/old/integration.yaml'
    cert = meta(certified=True)
    for mutant in ('name: z\nkind: framework\ncertified: true\n', meta(certified=True, kind='harness')):
        assert run(monkeypatch, repo, base, files=[{'status': 'modified', 'filename': p}], contents={
            f'{REPO}:{base}:{p}': cert, f'contributor/kyvvu-integrations:{HEAD}:{p}': mutant}, reviews=[])[0] != 0
    assert run(monkeypatch, repo, base, files=[{'status': 'modified', 'filename': p}], contents={
        f'{REPO}:{base}:{p}': cert + 'supported_versions:\n  x: ">=1"\n',
        f'contributor/kyvvu-integrations:{HEAD}:{p}': cert + 'supported_versions:\n  x: ">=2"\n'}, reviews=[])[0] == 0


def test_main_marker_live_and_hosts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, base = init_repo(tmp_path)
    f = [{'status': 'modified', 'filename': CERT}]
    body = flip_contents(base)
    assert run(monkeypatch, repo, base, files=f, contents=body,
               reviews=[rev(sha(base=base), login='MKaptein', commit_id=OTHER_HEAD)])[0] != 0
    assert run(monkeypatch, repo, base, files=f, contents=body,
               reviews=[rev(f'{DELEG}\n\n{sha(base=base)}', login='MKaptein', commit_id=HEAD)])[0] == 0
    hp = 'harnesses/kyvvu-claude/integration.yaml'
    hc = {f'{REPO}:{base}:{hp}': meta(certified=False, name='claude-code', kind='harness'),
          f'contributor/kyvvu-integrations:{HEAD}:{hp}': meta(certified=True, name='claude-code', kind='harness')}
    hf = [{'status': 'modified', 'filename': hp}]
    gr = rev(sha(base=base), login='MKaptein', commit_id=HEAD)
    rb, jb = live(False)
    ro, jo = live(True)
    assert run(monkeypatch, repo, base, files=hf, contents=hc, reviews=[gr], workflow_runs=rb, jobs=jb)[0] != 0
    assert run(monkeypatch, repo, base, files=hf, contents=hc, reviews=[gr], workflow_runs=ro, jobs=jo)[0] == 0
    for path in ('.github/workflows/certification-live.yml', 'scripts/live-agent-conformance.py'):
        changes = [*hf, {'filename': path, 'status': 'modified'}]
        assert run(monkeypatch, repo, base, files=changes, contents=hc, reviews=[gr], workflow_runs=ro, jobs=jo)[0]
    other = {key: value.replace('claude-code', 'custom') for key, value in hc.items()}
    assert run(monkeypatch, repo, base, files=hf, contents=other, reviews=[gr], workflow_runs=ro, jobs=jo)[0]
    for host in ('claude-code', 'acs'):
        path = f'harnesses/{host}/integration.yaml'
        c = {f'{REPO}:{base}:{path}': meta(certified=True, name=host, kind='harness'),
             f'contributor/kyvvu-integrations:{HEAD}:{path}': meta(certified=True, name=host, kind='harness') + 'supported_versions:\n  x: "2"\n'}
        assert run(monkeypatch, repo, base, files=[{'status': 'modified', 'filename': path}], contents=c, reviews=[])[0] != 0


def test_main_ceiling_flag_yaml_workflow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    repo, base = init_repo(tmp_path)
    assert run(monkeypatch, repo, base, files=[{'filename': f'd/{i}.md', 'status': 'modified'} for i in range(3000)])[0] == 0
    bad = flip_contents(base)
    bad[f'contributor/kyvvu-integrations:{HEAD}:{CERT}'] = meta(certified='"true"')
    assert run(monkeypatch, repo, base, files=[{'status': 'modified', 'filename': CERT}], contents=bad,
               reviews=[rev(sha(base=base), login='MKaptein', commit_id=HEAD)])[0] != 0
    mod = load()
    raw = b'name: d\nkind: framework\ncertified: true\ncertified: false\n'
    monkeypatch.setattr(mod, 'api', lambda _p: {'content': base64.b64encode(raw).decode(), 'encoding': 'base64'})
    with pytest.raises(SystemExit):
        mod.metadata(REPO, HEAD, 'frameworks/d/integration.yaml')
    w = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))
    chk = next(s for s in w['jobs']['approval']['steps'] if 'check-certification.py' in s.get('run', ''))
    assert w['permissions']['contents'] == 'read' and '--offline' in chk['run']
    assert 'commit_id' in (doc := CONTRIBUTING.read_text(encoding='utf-8')) and 'delegation' not in doc.lower()

@pytest.mark.parametrize('bad', [
    {'state': 'UNRECOGNIZED'}, {'user': None}, {'user': {'login': 'bad user'}}, {'id': True}, {'id': 0},
    {'id': 1}, {'submitted_at': '2026-03-19T13:1:00Z'}, {'submitted_at': '2026-02-31T23:59:59Z'},
])
def test_unidentifiable_decision_cannot_revive_an_earlier_approval(bad):
    checker = load()
    changed = dict(rev('new', state='CHANGES_REQUESTED', id=2), **bad)
    assert not checker.approved([rev(sha()), changed], {'owner'}, HEAD, BASE, 'author')


def test_malformed_review_context_or_missing_body_is_not_approval():
    approve = load().approved
    assert not approve([rev(None)], {'owner'}, HEAD, BASE, 'author')
    assert not approve([rev(sha())], {'owner', 'bad login'}, HEAD, BASE, 'author')
    assert not approve([rev(sha())], {'owner'}, HEAD, BASE, 'bad login')
    for head, base in [(HEAD[:-1], BASE), (HEAD, BASE[:-1])]:
        assert not approve([rev(sha(head, base), commit_id=head)], {'owner'}, head, base, 'author')


@pytest.mark.parametrize('change', [
    {'status': 'renamed', 'filename': CERT},
    {'status': 'modified', 'filename': CERT, 'previous_filename': CERT},
    {'status': 'unknown', 'filename': CERT}, {'status': 'modified', 'filename': ''},
])
def test_incoherent_file_entries_fail_closed(change):
    with pytest.raises(SystemExit):
        load().paths(change)


def test_api_responses_require_complete_pages_and_file_objects(monkeypatch):
    mod = load()
    for payload in ({}, [{}, None]):
        monkeypatch.setattr(mod, 'api', lambda _: payload)
        with pytest.raises(SystemExit):
            mod.api_pages('test')
    for payload in ({'encoding': 'text'}, {'encoding': 'base64', 'type': 'symlink'},
                    {'encoding': 'base64', 'content': 'W10='}):
        monkeypatch.setattr(mod, 'api', lambda _: payload)
        with pytest.raises(SystemExit):
            mod.metadata(REPO, HEAD, CERT)


def test_invalid_event_and_pr_mutation_fail_closed(monkeypatch, tmp_path):
    repo, base = init_repo(tmp_path)
    assert run(monkeypatch, repo, base, event_base='short')[0] == 2
    assert run(monkeypatch, repo, base, event_head='short')[0] == 2
    invalid = pr(base, n=0)
    invalid['head']['repo']['full_name'] = 'unknown-source'
    assert run(monkeypatch, repo, base, pr=invalid)[0]
    assert run(monkeypatch, repo, base, pr_after_first=pr(base, n=0, author='other'))[0]

@pytest.mark.parametrize('owners', ['[]', '{}', 'owner', '[""]', '["a", ""]', '["bad user"]'])
def test_invalid_maintainer_lists_block(monkeypatch, owners):
    mod = load()
    monkeypatch.setattr(mod.subprocess, 'check_output', lambda *_a, **_kw: 'owners: ' + owners)
    with pytest.raises(SystemExit):
        mod.load_owners(BASE)


def test_decoded_manifest_requires_unambiguous_base64_and_boolean(monkeypatch):
    mod = load()
    encoded = base64.b64encode(b'name: a\nkind: framework\ncertified: true\n').decode()
    for data in ('%' + encoded, encoded + '!'):
        monkeypatch.setattr(mod, 'api', lambda _: dict(encoding='base64', content=data))
        with pytest.raises(ValueError):
            mod.metadata(REPO, HEAD, CERT)
    monkeypatch.setattr(mod, 'api', lambda _: dict(encoding='base64', content='bmFtZTogYQ=='))
    assert mod.metadata(REPO, HEAD, CERT) == {'name': 'a'}


def test_file_paths_and_owners_are_bound_to_actual_identities():
    mod = load()
    for previous in ('', None, 1):
        with pytest.raises(SystemExit):
            mod.paths(dict(status='renamed', previous_filename=previous, filename=CERT))
    assert mod.paths(dict(status='added', filename=CERT)) == (None, CERT)
    for folder, name, kind in [('harnesses/kyvvu-claude', 'claude-code', 'framework'),
                               ('frameworks/c', 'acs', 'framework'), ('frameworks/x', 'x', 'harness'),
                               ('harnesses/x', 'x', 'framework')]:
        with pytest.raises(SystemExit):
            mod.requires_live(folder + '/integration.yaml', dict(certified=True, name=name, kind=kind))
    assert mod.requires_live('harnesses/kyvvu-acs/integration.yaml', dict(certified=True, name='acs', kind='harness'))


def test_pr_count_and_actor_cannot_be_substituted(monkeypatch, tmp_path):
    repo, base = init_repo(tmp_path)
    for request in [pr(base, n=False), pr(base, n=0, author='bad user')]:
        assert run(monkeypatch, repo, base, pr=request)[0]
    checker = load()
    monkeypatch.setattr(checker, 'api', lambda path: pr(base, n=3001) if '/files' not in path else pytest.fail(path))
    with pytest.raises(SystemExit):
        checker.snapshot(f'repos/{REPO}/pulls/17', REPO, HEAD, base)


def test_first_live_attempt_and_scope(monkeypatch):
    checker = load()
    runs, jobs = live()
    record = runs[HEAD]['workflow_runs'][0]
    job = jobs['99']['jobs'][0]
    monkeypatch.setattr(checker, 'api', lambda path: jobs['99'] if path.endswith('/jobs') else runs[HEAD])
    for ident, attempt, expected in [(1, 1, True), (1, 0, False), (99, True, False), (0, 1, False), (-1, 1, False)]:
        record.update(id=ident, run_attempt=attempt)
        job.update(run_id=ident, run_attempt=attempt)
        assert checker.live_host_verified(REPO, HEAD) is expected


def test_incomplete_invocations_refuse_before_api(monkeypatch):
    checker = load()
    monkeypatch.setattr(checker, 'api', lambda path: pytest.fail(path))
    monkeypatch.setenv('CERTIFICATION_HEAD', HEAD)
    monkeypatch.setenv('CERTIFICATION_BASE', BASE)
    for args in (['--pr', '1'], ['--repo', REPO], ['--repo', 'a', '--pr', '1'], ['--repo', REPO, '--pr', '0']):
        monkeypatch.setattr(sys, 'argv', [str(SCRIPT), *args])
        with pytest.raises(SystemExit) as exc:
            checker.main()
        assert exc.value.code == 2
    requested = []
    def api(path):
        requested.append(path)
        return [] if '/files' in path else pr(BASE, n=0)
    monkeypatch.setattr(checker, 'api', api)
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT), '--repo', REPO, '--pr', '1'])
    checker.main()
    assert requested.count(f'repos/{REPO}/pulls/1') == 2
