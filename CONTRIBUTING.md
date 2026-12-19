# Contributing

Open a normal pull request here. Run the CI checks locally before requesting review. By contributing you accept [the CLA](CLA.md), copied from the manifests contribution agreement.

Follow CODE_OF_CONDUCT.md. Report vulnerabilities using SECURITY.md.

Use Python 3.13 and uv 0.12.5 (`.python-version` pins the workspace default).
CI also checks package suites on Python 3.11, 3.12 and 3.14. CrewAI supports
Python 3.11–3.13 and is excluded from the Python 3.14 workspace.

```sh
python3 scripts/prepare-workspace.py
uv sync --all-packages --all-extras --group lint
make lock-check version-check
make check
```

CrewAI shares the workspace and root lock; the hosted API's dependency conflict
does not apply here. Every package is checked from its own directory, and CI
syncs its declared extras before ruff, strict mypy and pytest. `make test` runs
all package suites plus the repository layout and dependency boundary checks.
The shared contract suite is included in each integration's tests.

The workspace pins the public engine source repository in the root uv source
table. No engine source is copied here. At engine release the pin may switch to
PyPI. Package checks use the pinned engine. Published status, on pull requests
and scheduled runs, uses the newest stable PyPI engine satisfying each
integration's engine requirement. Before a compatible release exists, it uses
the pin and labels the result "checked against engine <sha> (unreleased)". An
index or installation failure fails the status run. Scheduled pre-release
results remain separate and do not update published badges.

CI checkouts use `persist-credentials: false` and do not require repository
tokens for the public engine source. Do not put credentials in the source URL or
lockfile. The publishing workflow builds package distributions without
installing runtime dependencies. See Releasing below for independent promotion
and approval.

`python3 scripts/test-integrations-release.py CHECKOUT ENGINE_WHEEL` checks every
integration against a release engine wheel and restores the source manifest and
lock afterward. It is the entry point for the platform pre-release job.

Edit `scripts/build_backend.py` and run `python3 scripts/sync-build-backend.py`
when changing wheel provenance. Package copies let source distributions build
without this checkout. Preparation uses the pinned source commit only for the
initial tree without a Git HEAD; committed checkouts record their own commit.

Tests which assert private deployment source, private demos, CLI scaffolding or
the docs site's build process remain the source repository's responsibility.
This checkout checks the moved packages, public package pages, zoo consumers,
wheel resources, shared AAG contract, integration layout and dependency rule.
The docs site remains separate; package pages are the sources to consume here.

For sandboxed local runs, set `XDG_RUNTIME_DIR` to a short writable directory
with mode 0700 and `XDG_DATA_HOME` to a writable data directory. Claude's socket
fixtures use short temporary paths through the test runner. CrewAI's transitive
Python `uv` dependency can differ from our tool version; scripts inherit the
calling tool's `UV` path so nested commands keep using uv 0.12.5.

## Integration kinds and status

A framework integration lives in `frameworks/` and imports the engine into the
application process. A harness integration lives in `harnesses/`; its stateless hook
forwards events to a separate `kyvvu-serve` process. Declare exactly one kind in
`integration.yaml`. CI rejects a package in the other kind's folder.

Copy the [framework skeleton](utilities/skeletons/framework/) or
[harness skeleton](utilities/skeletons/harness/) and follow the
[factory guide](utilities/README.md). Keep the generated files, replace tokens,
and write the README. A skeleton can be contributed before its verification
path is implemented. Its missing verification steps are listed by CI.

The [shared suite](utilities/integration-tests/) computes three statuses:

| Status | Requirements |
| --- | --- |
| contributed | Declared kind, correct folder and skeleton layout; normal package checks, dependency boundaries, lock, secret scan and CLA pass. |
| verified | All common and kind-specific steps pass against the checked engine. For harness integrations, the installed hook command runs as a subprocess against a real sidecar or Guardian, with observed tool effects, combined with the cited upstream contract that it honours the hook answer. Empty, skipped or missing tests do not count. |
| certified | Verified, plus `certified: true` approved by a Kyvvu code owner. For harness integrations, a current-commit live run with the real agent must demonstrate enforcement. Kyvvu maintains contact with the maintainers, gives advance engine-change notice and provides the logo and a free platform account. |

Never edit statuses by hand. Run:

```sh
uv run --no-sync python -m kyvvu_integration_tests.status
```

This writes root `STATUS.md` and the generated status blocks in package READMEs
and documentation pages. Include these generated changes with your contribution.
On each pull request and every six hours a read-only job saves the tables,
package pages, regression lists and test results in one artifact. Scheduled
runs also test the candidate engine when one is available.

On scheduled and manual runs from `main`, two separate jobs use the renderer
and certification flags from that exact revision. They reconstruct the reports
from the saved results. Every report, badge and regression list must match.
The release is compared with the published baseline and the candidate with
that run’s release. Only the release updates package badges.

One job requests an App token only if validated pages changed, then opens a
pull request. The other uses `issues: write` to report a loss of verification
once per integration. It names the failing steps, owners and tested engine,
including the source revision when the engine is unreleased.

Each integration supplies `tests/test_factory_contract.py` for the shared
capture contract and `tests/verification.yaml` selecting native acceptance tests
for the remaining steps. Conformance additionally requires a upstream replay driver
returning observed engine decisions, execution and exporter evidence for every
policy case from the pinned engine source. See the suite README for the driver
contract. An engine-only replay cannot verify an integration. Harness verification
proves the installed hook contract using subprocesses and real transport; it
does not imply a live agent was exercised. The cited upstream decision contracts
and precise evidence limits appear in [CONFORMANCE.md](CONFORMANCE.md).

### Requesting certification

A different owner listed in `.github/kyvvu-owners.yaml` on the base commit
must approve a certification change. This includes removing a certification
or changing the name, kind or path of a certified integration. The owner's
most recent decisive review must approve the current head. GitHub may update
a review’s `commit_id` during branch synchronization, so the review must also
identify the commits the owner reviewed.

Put the following line first in the approval, replacing each placeholder
with the corresponding full lowercase commit SHA. Review again when either
commit changes.

```text
Reviewed head <head-sha> against base <base-sha>.
```

A harness also needs a successful live probe at that exact head. The probe
currently exercises Claude Code and ACS. A skipped step supplies no evidence.
Land changes to the probe before asking it to certify a harness.

Protect the owners list and integration manifests with `.github/CODEOWNERS`.
Require the Certification approval check and code-owner review in branch
protection. Verification must pass independently. Kyvvu's maintainer
relationship and benefits agreement remain separate requirements.

## Releasing

Publication belongs to this repository. A package tag uploads to TestPyPI and
creates an immutable release record; a separate approved promotion uploads the
same bytes to PyPI. The platform never dispatches our publishing workflow.

Before enabling promotion, an administrator configures the `pypi` environment
with a deployment branch policy allowing `main` only. PyPI uploads use Trusted
Publishing: each PyPI project lists the publisher `Kyvvu/kyvvu-integrations`,
workflow `promote.yml`, environment `pypi`, so no PyPI token is stored anywhere.
A new package needs a PyPI owner to add a pending publisher with the same
fields before its first promotion. Set the environment
variables `RELEASE_APPROVERS` to `vadim-kyvvu MKaptein` (space-separated GitHub
logins) and `PYPI_PUBLISH_ENABLED` to `false` until the release window. Remove
both control names from organization and repository variables: promotion refuses
such collisions so GitHub's variable fallback cannot authorize a run. Configure
`TEST_PYPI_TOKEN` for tag uploads and for the `pypi` environment's rehearsals.
Enable immutable releases. Configure two tag rulesets on `refs/tags/*-v*`:
creation with repository admins as the only bypass actors, and update/deletion
with no bypass actors. These settings are operator prerequisites, outside the
workflow code.

1. Merge the version and changes into `main`; wait for its successful `ci.yml`
   push run. Create the registered `<prefix>-v<version>` tag at that commit.
   `publish.yml` builds once, retains the wheel and sdist as the `distribution`
   run artifact, uploads those files to TestPyPI with hash-aware `uv publish
   --check-url`, then creates a draft GitHub Release, attaches
   `release-record.json`, and publishes it. The record binds distribution,
   version, tag, commit, publish workflow run ID, and every filename and SHA256.
2. Review the immutable record and its SHA256. An agent operating with Vadim's
   credentials may dispatch promotion only after Vadim explicitly approves the
   exact tags, commits and record hashes, individually or as a listed batch,
   and that approval is recorded on the release issue. A retry reuses approval
   only for unchanged artifacts and scope. Otherwise Vadim dispatches himself.
3. Set the **environment** `PYPI_PUBLISH_ENABLED=true` for the approved release.
   Dispatch `promote.yml` at branch `main`, with input `tag`. The first step
   checks main, `github.triggering_actor` against the environment approvers,
   and the enable flag. Promotion verifies tag ancestry, successful main CI,
   immutable published record identity and successful tag-build run binding.
   It downloads and hashes the exact TestPyPI inventory, installs the local
   wheel in a fresh venv with dependencies from `https://pypi.org/simple` only,
   and imports its module. Missing dependency floors on PyPI stop promotion.
   It uploads the same files using `uv publish --check-url`, then downloads
   and verifies the exact PyPI inventory. Missing, changed or extra files fail.
4. Publish dependencies first. For 2.0: engine then CLI are published by the
   platform; promote integrations in order templates, sdk (distribution `kyvvu`),
   claude, acs, langchain, langgraph, crewai. Then re-run the platform docs
   publication, which independently checks the frozen integration bytes on PyPI.
   Close the environment enable flag after the release window.

This is an operational approval gate, not protection against repository writers.
Today main requires a PR but no approval: a writer could merge a workflow on main
that uses the `pypi` environment. The boundary is narrower than a repository PyPI
secret accessible to every branch's workflows. When this repository becomes
public, add required reviewers to `pypi` (available on all plans for public
repositories). Private Team repositories do not have that reviewer gate.

### Recovery and rehearsal

Use **Re-run failed jobs** on the original publish run. Successful build and
artifact are retained; bytes must never be rebuilt after any upload. A build
failure before any upload permits a full re-run. Failed-job recovery must occur
before the retained artifact expires (90 days); otherwise bump the version.
The record step handles exactly four states for the tag:

- No release: create a draft, attach the record, publish.
- Draft left by a partial attempt: delete that draft and recreate it.
- Published with a byte-for-byte identical record from this same `run_id`:
  accept it. The attempt number is intentionally excluded from the record;
  a later successful attempt makes the build run eligible for promotion.
- Any other published state, including a different record or run ID: the tag
  is burnt. Bump the version and create a new tag. Never delete or move a tag.

Promotion can be retried with the same approval for unchanged artifacts;
`--check-url` checks hashes of already uploaded files, and final inventory
verification also rejects extras. Fix a dependency's PyPI availability before
retrying a clean-room failure. Do not rebuild or replace recorded bytes.

Before the release, use the stdlib-only `kyvvu-release-rehearsal` project in
`rehearsal/`, tag prefix `rehearsal` (initial version `0.0.1`). It is outside the
normal workspace, integration catalogue and docs. Merge each version bump and
wait for CI, push its tag, then dispatch `promote.yml` at main with
`rehearsal=true`. Only this distribution is accepted in rehearsal, and it can
never be promoted to PyPI. The same ref, approver, CI, record, immutability and
inventory checks run, and the environment's `PYPI_PUBLISH_ENABLED` must be
`true` as for a real promotion. The clean-room index and upload target are
TestPyPI, using `TEST_PYPI_TOKEN`, in a separate `rehearse` job that has no
`id-token` permission. This exercises upload idempotence but **does not exercise
production Trusted Publishing** (the OIDC exchange with PyPI).

Rehearse refusal from a non-main ref and by a non-approver; verify a production
promotion refuses a closed enable flag. Exercise failed-job recovery with a draft
left before publication and with publication completed before a later step
failed, keeping the same run ID and retained build artifact. Local injected tests
cover these states; the operator must also exercise them on GitHub before G3.

CI's interim `lowest-direct` job checks third-party floors only. Workspace
siblings and the engine source pin override published sibling/engine floors;
move to installed-package floor testing when the engine source moves to PyPI
(2.1).
