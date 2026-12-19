"""Require current, independent owner approval for changes to certification."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import json
import os
import re
import subprocess
from typing import Any, NamedTuple
from urllib.parse import quote

import yaml


SHA = re.compile('[0-9a-f]{40}')
REPO = re.compile(r'[\w.-]+/[\w.-]+', re.ASCII)
DELEGATION = 'Approved by the operator agent under the repository owner’s delegation.'
MARKER = re.compile(r'Reviewed head ([0-9a-f]{40}) against base ([0-9a-f]{40})\.')
MAX_FILES = 3000
LIVE_WORKFLOW = '.github/workflows/certification-live.yml'
LIVE_PROBE = {LIVE_WORKFLOW, 'scripts/live-agent-conformance.py', 'scripts/prepare-workspace.py'}
LIVE_HOSTS = {'harnesses/kyvvu-claude/integration.yaml': 'claude-code',
              'harnesses/kyvvu-acs/integration.yaml': 'acs'}


def api(path: str) -> Any:
    return json.loads(subprocess.check_output(['gh', 'api', path]))


def api_pages(path: str, *, ceiling: int = 1000) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for page in range(1, ceiling // 100 + 2):
        batch = api(f'{path}?per_page=100&page={page}')
        if not isinstance(batch, list) or not all(isinstance(item, dict) for item in batch):
            raise SystemExit('Malformed API response')
        result.extend(batch)
        if len(result) > ceiling:
            break
        if len(batch) < 100:
            return result
    raise SystemExit('API pagination cap exceeded')


def valid_login(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9_.-]+(?:\[bot\])?', value))


def load_owners(base: str) -> set[str]:
    raw = subprocess.check_output(['git', 'show', base + ':.github/kyvvu-owners.yaml'])
    data = yaml.safe_load(raw)
    owners = data.get('owners') if isinstance(data, dict) else None
    if not isinstance(owners, list) or not owners or not all(map(valid_login, owners)):
        raise SystemExit('Invalid or missing owner list on the trusted base')
    return set(owners)


def parse_reviewed_shas(body: Any) -> tuple[str, str] | None:
    if not isinstance(body, str):
        return None
    lines = body.replace('\r\n', '\n').split('\n')
    first = lines[2] if len(lines) >= 3 and lines[:2] == [DELEGATION, ''] else lines[0]
    match = MARKER.fullmatch(first)
    return (match[1], match[2]) if match else None


def review_order(review: dict[str, Any]) -> tuple[str, int]:
    submitted = review['submitted_at']
    # Pending reviews can receive IDs before other reviews are submitted.
    if datetime.strptime(submitted, '%Y-%m-%dT%H:%M:%SZ').strftime('%Y-%m-%dT%H:%M:%SZ') != submitted:
        raise ValueError('Invalid review timestamp')
    return submitted, review['id']


def latest_decisions(reviews: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    seen = set()
    for review in reviews:
        rid = review['id']
        if type(rid) is not int or rid <= 0 or rid in seen:
            raise ValueError('Invalid review ID')
        seen.add(rid)
        if review['state'] in {'COMMENTED', 'PENDING'}:
            continue
        if review['state'] not in {'APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'}:
            raise ValueError('Unexpected review state')
        login = review['user']['login']
        if not valid_login(login):
            raise ValueError('Invalid review author')
        key = login.lower()
        latest[key] = max(review, latest.get(key, review), key=review_order)
    return latest


def approved(reviews: list[dict[str, Any]], owners: set[str], head: str, base: str, author: str) -> bool:
    try:
        if not all(map(SHA.fullmatch, (head, base))) or not valid_login(author):
            return False
        if not all(map(valid_login, owners)):
            return False
        eligible = {owner.lower() for owner in owners} - {author.lower()}
        latest = latest_decisions(reviews)
    except (ValueError, KeyError, TypeError):
        return False
    # GitHub can retarget commit_id when updating a PR branch. Also require the
    # exact pair the owner put in the review, even when the head stayed fixed.
    return any(user in eligible and review['state'] == 'APPROVED' and review.get('commit_id') == head
               and parse_reviewed_shas(review.get('body')) == (head, base)
               for user, review in latest.items())


def metadata(repository: str, ref: str, path: str) -> dict[str, Any]:
    blob = api(f'repos/{repository}/contents/{quote(path)}?ref={ref}')
    if blob.get('encoding') != 'base64' or blob.get('type', 'file') != 'file':
        raise SystemExit('Expected an integration file')
    raw = base64.b64decode(blob['content'].replace('\n', ''), validate=True)
    node = yaml.compose(raw, Loader=yaml.SafeLoader)
    if not isinstance(node, yaml.MappingNode):
        raise SystemExit('Invalid metadata')
    keys = [key.value for key, _ in node.value]
    if len(set(keys)) != len(keys) or '<<' in keys:
        raise SystemExit('Ambiguous integration metadata')
    value = yaml.safe_load(raw)
    if not isinstance(value, dict) or ('certified' in value and type(value['certified']) is not bool):
        raise SystemExit('Invalid certification flag')
    return value


def certified_identity(data: dict[str, Any] | None, path: str | None) -> tuple[Any, ...] | None:
    if not data or not data.get('certified'):
        return None
    return path, data.get('name'), data.get('kind')


def changed(before: dict[str, Any] | None, after: dict[str, Any] | None,
            before_path: str | None = None, after_path: str | None = None) -> bool:
    return certified_identity(before, before_path) != certified_identity(after, after_path)


def successful(item: dict[str, Any]) -> bool:
    return item.get('status') == 'completed' and item.get('conclusion') == 'success'


def matches(item: dict[str, Any], **fields: Any) -> bool:
    return all(type(item.get(key)) is type(value) and item[key] == value for key, value in fields.items())


def successful_probe(job: dict[str, Any], run: dict[str, Any]) -> bool:
    if not matches(job, name='live-host', run_id=run['id'], run_attempt=run['run_attempt'], head_sha=run['head_sha']):
        return False
    observed = [s for s in job.get('steps', []) if s.get('name') == 'Observe real host enforcement']
    return successful(job) and len(observed) == 1 and successful(observed[0])


def live_host_verified(repository: str, head: str) -> bool:
    runs = api(f'repos/{repository}/actions/workflows/certification-live.yml/runs?head_sha={quote(head)}')
    for run in runs['workflow_runs']:
        if not (successful(run) and run.get('repository', {}).get('full_name') == repository
                and matches(run, head_sha=head, event='workflow_dispatch', path=LIVE_WORKFLOW)):
            continue
        ident, attempt = run.get('id'), run.get('run_attempt')
        if not all(type(n) is int and n > 0 for n in (ident, attempt)):
            continue
        jobs = api(f'repos/{repository}/actions/runs/{ident}/attempts/{attempt}/jobs')
        if any(successful_probe(job, run) for job in jobs['jobs']):
            return True
    return False


class Pull(NamedTuple):
    author: str
    source: str
    changes: tuple[tuple[str | None, str | None], ...]


def paths(entry: dict[str, Any]) -> tuple[str | None, str | None]:
    status = entry['status']
    name = entry['filename']
    previous = entry.get('previous_filename')
    if not isinstance(name, str) or not name:
        raise SystemExit('Missing path')
    if status == 'renamed':
        if not isinstance(previous, str) or not previous:
            raise SystemExit('Missing previous path')
        return previous, name
    if status == 'copied':
        return None, name
    if previous is not None or status not in {'added', 'removed', 'modified', 'changed', 'unchanged'}:
        raise SystemExit('Unexpected file operation')
    return None if status == 'added' else name, None if status == 'removed' else name


def snapshot(url: str, repository: str, head: str, base: str) -> Pull:
    pr = api(url)
    if (pr['head']['sha'], pr['base']['sha']) != (head, base) or pr['base']['repo']['full_name'] != repository:
        raise SystemExit('PR changed since this run started')
    count, author = pr['changed_files'], pr['user']['login']
    if type(count) is not int or not 0 <= count <= MAX_FILES or not valid_login(author):
        raise SystemExit('Invalid PR metadata')
    source = pr['head']['repo']['full_name']
    if not REPO.fullmatch(source):
        raise SystemExit('Invalid source')
    files = api_pages(url + '/files', ceiling=MAX_FILES)
    if len(files) != count or len({entry['filename'] for entry in files}) != count:
        raise SystemExit('Incomplete PR file list')
    return Pull(author, source, tuple(paths(entry) for entry in files))


def manifest(repository: str, sha: str, path: str | None) -> dict[str, Any] | None:
    if path and path.split('/')[-1] == 'integration.yaml':
        return metadata(repository, sha, path)
    return None


def requires_live(path: str | None, data: dict[str, Any] | None) -> bool:
    if not path or not data or not data.get('certified'):
        return False
    kind, name = data.get('kind'), data.get('name')
    if kind != 'harness' and not path.startswith('harnesses/') and name not in LIVE_HOSTS.values():
        return False
    if path not in LIVE_HOSTS or LIVE_HOSTS[path] != name or kind != 'harness':
        raise SystemExit('No live probe for this integration')
    return True


def check(pr: Pull, repository: str, head: str, base: str) -> bool:
    approval = live = False
    for old, new in pr.changes:
        before = manifest(repository, base, old)
        after = manifest(pr.source, head, new)
        approval |= changed(before, after, old, new)
        live |= requires_live(new, after)
    if live:
        if any(path in LIVE_PROBE for pair in pr.changes for path in pair):
            raise SystemExit('Land changes to the live probe separately from certification')
        if not live_host_verified(repository, head):
            raise SystemExit('Harness certification requires successful live enforcement at this head')
    return approval


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--pr', type=int, required=True)
    args = parser.parse_args()
    head = os.environ.get('CERTIFICATION_HEAD', '')
    base = os.environ.get('CERTIFICATION_BASE', '')
    if not SHA.fullmatch(head) or not SHA.fullmatch(base) or not REPO.fullmatch(args.repo) or args.pr <= 0:
        parser.error('Expected a PR and its full event head and base revisions')
    url = f'repos/{args.repo}/pulls/{args.pr}'
    pr = snapshot(url, args.repo, head, base)
    if check(pr, args.repo, head, base):
        reviews = api_pages(url + '/reviews')
        if not approved(reviews, load_owners(base), head, base, pr.author):
            raise SystemExit('A different Kyvvu owner must approve the exact head and base')
    if snapshot(url, args.repo, head, base) != pr:
        raise SystemExit('PR changed during the check')


if __name__ == '__main__':
    main()
