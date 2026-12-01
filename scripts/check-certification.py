"""Require a current-head Kyvvu owner approval when certification changes."""
from __future__ import annotations

import argparse
import base64
from urllib.parse import quote
import json
import subprocess
from typing import Any

import yaml


def api(path: str) -> Any:
    return json.loads(subprocess.check_output(['gh', 'api', path], text=True))


def api_pages(path: str) -> list[dict[str, Any]]:
    result = []
    page = 1
    while True:
        batch = api(f'{path}?per_page=100&page={page}')
        if not isinstance(batch, list):
            raise ValueError(f'Expected an API list: {path}')
        result.extend(batch)
        if len(batch) < 100:
            return result
        page += 1


def approved(reviews: list[dict[str, Any]], owners: set[str], head: str) -> bool:
    latest = {review['user']['login']: review for review in sorted(reviews, key=lambda item: item['id'])
              if review['state'] in {'APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'}}
    return any(user in owners and review['state'] == 'APPROVED' and review['commit_id'] == head
               for user, review in latest.items())


def changed(before: dict[str, Any] | None, after: dict[str, Any] | None) -> bool:
    return (before or {}).get('certified', False) != (after or {}).get('certified', False)


def metadata(repository: str, ref: str, path: str) -> dict[str, Any]:
    blob = api(f"repos/{repository}/contents/{quote(path)}?ref={quote(ref)}")
    value = yaml.safe_load(base64.b64decode(blob['content']))
    if not isinstance(value, dict):
        raise ValueError(f'Invalid integration metadata: {path}')
    return value


def live_host_verified(repository: str, head: str) -> bool:
    runs = api(f'repos/{repository}/actions/workflows/certification-live.yml/runs?head_sha={quote(head)}')
    for run in runs['workflow_runs']:
        if run['head_sha'] != head or run['conclusion'] != 'success':
            continue
        jobs = api(f"repos/{repository}/actions/runs/{run['id']}/jobs")
        if any(step['name'] == 'Observe real host enforcement' and step['conclusion'] == 'success'
               for job in jobs['jobs'] for step in job.get('steps', [])):
            return True
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--pr', type=int, required=True)
    args = parser.parse_args()
    base = f'repos/{args.repo}/pulls/{args.pr}'
    details = api(base)
    files = api_pages(base + '/files')
    certification_changed = False
    for file in files:
        if not file['filename'].endswith('/integration.yaml'):
            continue
        before = None if file['status'] == 'added' else metadata(
            details['base']['repo']['full_name'], details['base']['sha'], file.get('previous_filename', file['filename']),
        )
        after = None if file['status'] == 'removed' else metadata(
            details['head']['repo']['full_name'], details['head']['sha'], file['filename'],
        )
        certification_changed |= changed(before, after)
        if (after or {}).get('certified') and (after or {}).get('name') in {'claude-code', 'acs'}:
            if not live_host_verified(args.repo, details['head']['sha']):
                raise SystemExit('Agent certification requires successful live Claude Code enforcement at this head')
    if not certification_changed:
        return
    # Always read the trusted base's owner list, never a PR's edited allowlist.
    raw = subprocess.check_output([
        'git', 'show', details['base']['sha'] + ':.github/kyvvu-owners.yaml',
    ], text=True)
    owners = set(yaml.safe_load(raw)['owners'])
    reviews = api_pages(base + '/reviews')
    if not approved(reviews, owners, details['head']['sha']):
        raise SystemExit('Certification changed: a Kyvvu code owner must approve the current PR head')


if __name__ == '__main__':
    main()
