# Contributing

Thank you for helping to improve Kyvvu. Bug reports, fixes, manifests and new integrations are all welcome.

## What goes where

| What you have | Where it goes |
| --- | --- |
| A question, an idea, a proposal for a new integration or manifest, or something you built | [Kyvvu Discussions](https://github.com/orgs/Kyvvu/discussions) |
| A bug in an integration or a behavior template, or a policy that blocks too much or too little | [Issues of kyvvu-integrations](https://github.com/Kyvvu/kyvvu-integrations/issues) |
| A bug in the engine, a rule type or the `kyvvu` command | [Issues of kyvvu-engine](https://github.com/Kyvvu/kyvvu-engine/issues) |
| A problem with the platform, your account or billing, or an idea for the platform | **Send feedback** on the [platform](https://platform.kyvvu.com), in the menu with your name. If you cannot sign in, mail support@kyvvu.com. |
| A security problem | Mail security@kyvvu.com. Do not post it in public. |

If you are not sure where something belongs, start a discussion. When it turns out to be a bug or a
planned change, we open an issue and link it.

Before you paste logs or traces, remove API keys, agent keys, prompts and customer data. For a bug, tell us
the package version, the steps to reproduce it, what happened and what you expected.

## Sending a change

1. For a small fix, open a pull request here. For a larger change or a new integration, start a
   [discussion](https://github.com/orgs/Kyvvu/discussions) first, so that we can agree on the approach before you do the work.
2. Run the checks below before you ask for a review.
3. By contributing you accept [the CLA](CLA.md), copied from the manifests contribution agreement.

A new integration starts from a skeleton. See [Integration kinds and status](#integration-kinds-and-status).
A new manifest goes to [Kyvvu/manifests](https://github.com/Kyvvu/manifests).

Follow [the code of conduct](CODE_OF_CONDUCT.md), and report vulnerabilities as [SECURITY.md](SECURITY.md) says.

## Setup and checks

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

CI runs once per pull request revision and again on each push to `main`.
New revisions cancel older runs of the same pull request. Every main commit
keeps its own run for release promotion. The required `checks` job waits for
all package and repository jobs. A failure, cancellation or skipped job blocks
the check.

The package matrix reads the members of `uv.lock`. Each GitHub-hosted job has
its own workspace and environment. To reproduce one job after preparation,
run `UV_PYTHON=3.12 python3 scripts/check-packages.py --parallel --package kyvvu-hermes`.
Long suites use pytest-xdist with work stealing. Set
`PYTEST_XDIST_AUTO_NUM_WORKERS=2` to limit local workers, or omit `--parallel`
for a serial run. Stub and example suites still run in separate processes.

The workspace pins the public engine source repository in the root uv source
table. No engine source is copied here. At engine release the pin may switch to
PyPI. Package checks use the pinned engine. Published status, on pull requests
and scheduled runs, uses the newest stable PyPI engine satisfying each
integration's engine requirement. Before a compatible release exists, it uses
the pin and labels the result "checked against engine <sha> (unreleased)". An
index or installation failure fails the status run. Scheduled pre-release
results remain separate and do not update published badges.

The status runner's `--parallel` option distributes verification steps within
one integration. The largest native test batches also use two workers. The
controller checks the full test inventory and collects evidence before the
next engine install. The status job uses the Linux Claude Code binary locked
in `.github/claude-code/` with the local test provider.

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
fixtures use short temporary paths of their own. CrewAI's transitive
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

A registered package tag uploads to TestPyPI and records the exact wheel and
source archive in an immutable GitHub Release. A separate promotion copies
those same bytes to PyPI. The platform never dispatches this workflow.

### Set up publication

Protect the `pypi` environment so only the `main` branch can deploy. Require
approval from one of `vadim-kyvvu` and `MKaptein`. Disable administrator
bypass. Each project on PyPI must trust the publisher
`Kyvvu/kyvvu-integrations`, workflow `promote.yml`, environment `pypi`.
A PyPI owner must configure a pending publisher before a project's first
upload. Production uses OIDC and needs no stored PyPI token.

Keep the following controls on the environment only. The workflow refuses
organization or repository variables with either name.

- Set `RELEASE_APPROVERS` to `vadim-kyvvu MKaptein`.
- Leave `PYPI_PUBLISH_ENABLED` set to `false` outside the release window.

Configure `TEST_PYPI_TOKEN` for tag uploads and rehearsals. Enable immutable
releases. Protect creation of `refs/tags/*-v*` with a ruleset allowing only
repository admins to bypass it. A second ruleset forbids updates and deletion
with no bypass.

### Prepare and review one packet

1. Merge each version change to `main` and wait for a successful `ci.yml`
   push run. Create each approved `<prefix>-v<version>` tag at its tested
   commit. The `publish.yml` workflow builds once, saves the `distribution`
   artifact, uploads to TestPyPI and attaches `release-record.json` to the
   GitHub Release.
2. Run `promote.yml` from `main` with `approved_digest` empty. This previews
   the release without entering the protected environment. Supply a single
   tag or a comma-separated list without spaces in `tag`. List each package
   once, in dependency order. For example, use
   `templates-v1.3.1,sdk-v2.0.1,langgraph-v2.0.1`.
3. Inspect the preflight summary. It binds the execution revision, target,
   ordered tags, package commits, build runs, record hashes, filenames and
   file hashes to one SHA-256 digest. Preflight checks ancestry, successful
   main CI, the successful tag build and the immutable record for every
   package. A separate disposable runner verifies each package against
   TestPyPI, installs its wheel and imports its module. Smoke tests have
   no publication credentials. Missing dependency floors on the target
   index must be resolved first.
4. An agent operating with Vadim's credentials may request promotion only
   after Vadim explicitly approves the exact packet and that approval is
   recorded on the release issue. Otherwise Vadim dispatches it himself.
   During the approved window set the environment variable
   `PYPI_PUBLISH_ENABLED` to `true`. Dispatch the same tags at the same
   `main` revision with the packet SHA-256 in `approved_digest`. A changed
   selection, revision or release record requires a new preview and approval.
5. The preflight and smoke jobs run again. Check the digest in this run's
   summary before approving the single `pypi` deployment for the packet.
   The release job checks the triggering actor, branch and environment
   controls. It stages every file from TestPyPI and rechecks the full packet
   before its first upload. It never installs or imports a candidate. Each
   upload uses `uv publish --check-url` and verifies the published inventory
   before proceeding. Close the enable flag after the release window.

For 2.0 the platform publishes the engine and CLI first. Integration order
is templates, sdk (distribution `kyvvu`), claude, acs, langchain, langgraph,
crewai, hermes. Re-run platform docs publication afterwards to verify the published
integration bytes independently.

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

PyPI uploads are sequential. A failure can leave earlier packages published.
Retry the same packet only if its digest and scope are unchanged.
`--check-url` checks hashes of previously uploaded files. Final verification
also rejects extras. Fix a dependency's PyPI availability before
retrying a clean-room failure. Do not rebuild or replace recorded bytes.

Before the release, use the stdlib-only `kyvvu-release-rehearsal` project in
`rehearsal/`, tag prefix `rehearsal` (initial version `0.0.1`). It is outside the
normal workspace, integration catalogue and docs. Merge each version bump and
wait for CI and push its tag. Use the same preview and digest procedure
above with `rehearsal=true` on both runs and only one rehearsal tag. Only this distribution is accepted in rehearsal, and it can
never be promoted to PyPI. The same ref, approver, CI, record, immutability and
inventory checks run, and the environment's `PYPI_PUBLISH_ENABLED` must be
`true` as for a real promotion. The isolated smoke job uses TestPyPI. The `rehearse` job uploads with `TEST_PYPI_TOKEN` and has no `id-token`
permission. This exercises upload idempotence but **does not exercise
production Trusted Publishing** (the OIDC exchange with PyPI).

Rehearse refusal from a non-main ref and by a non-approver; verify a production
promotion refuses a closed enable flag. Exercise failed-job recovery with a draft
left before publication and with publication completed before a later step
failed, keeping the same run ID and retained build artifact. Local injected tests
cover these states; the operator must also exercise them on GitHub before G3.

CI's interim `lowest-direct` matrix checks third-party floors only. Each job
syncs all packages with `--resolution lowest-direct` and keeps that environment
for its package or the repository tests. Workspace siblings and the engine
source pin override the published sibling and engine floors. Move to
installed-package floor testing when the engine source moves to PyPI (2.1).
