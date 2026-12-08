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

Before the engine's public export, contributors need read access to the pinned
source repository in the root uv source table. No engine source is copied here.
At the release candidate the source switches to the public engine repository;
at release it switches to PyPI. Package checks use the pinned engine. Published
status, on pull requests and scheduled runs, uses the newest stable PyPI engine
satisfying each integration's engine requirement. Before a compatible release
exists, it uses the pin and labels the result "checked against engine <sha>
(unreleased)". An index or installation failure fails the status run. Scheduled
pre-release results remain separate and do not update published badges.

An operator must create the Actions secret `PLATFORM_READ_KEY`: a read-only
fine-grained token with Contents read permission on the pinned source repository.
CI supplies it through `scripts/git-askpass.sh` only when Git requests credentials.
Do not put credentials in the source URL or lockfile. Fork pull requests cannot
read this secret; a maintainer must run their checks in a trusted branch after
review. The publishing workflow builds packages without resolving the private
runtime dependency. Publishing to PyPI stays closed until the repository variable
`PYPI_PUBLISH_ENABLED` is `true`. Tag pushes upload only to TestPyPI;
PyPI requires an approved manual dispatch with frozen candidate hashes.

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
The workflow uploads the computed table as an artifact on each pull request and
every six hours. Both scheduled engine runs retain their own table. When an
integration loses verified relative to the previously published release baseline, the scheduled job
opens one issue naming its failing steps and code owners. It uses `GITHUB_TOKEN`
with `issues: write`; no separate issue token is needed.

Each integration supplies `tests/test_factory_contract.py` for the shared
capture contract and `tests/verification.yaml` selecting native acceptance tests
for the remaining steps. Conformance additionally requires a upstream replay driver
returning observed engine decisions, execution and exporter evidence for every
policy case from the pinned engine source. See the suite README for the driver
contract. An engine-only replay cannot verify an integration. Harness verification
proves the installed hook contract using subprocesses and real transport; it
does not imply a live agent was exercised. The cited upstream decision contracts
and precise evidence limits appear in [CONFORMANCE.md](CONFORMANCE.md).

Certification changes require approval of the current PR head by an owner from
`.github/kyvvu-owners.yaml` on the trusted base branch. Protect that file and
`integration.yaml` through `.github/CODEOWNERS`; configure branch protection to
require code-owner review and the Certification approval check. Certification
is refused whenever verification fails. Changing the flag does not replace
Kyvvu's maintainer relationship and benefits agreement.

### Frozen candidate publishing

Tag pushes build candidates only into TestPyPI. They cannot upload rebuilt bytes
to PyPI. For G5 dispatch `publish.yml` at `main` with `target=pypi`, `package`,
`commit`, `tag`, and `candidate_hashes` containing the platform-frozen JSON map
`{"filename": "sha256"}` for that distribution. The workflow downloads the exact
TestPyPI inventory, checks every hash and the wheel's embedded commit, uploads
those same bytes, then downloads and checks PyPI's exact inventory. Missing,
additional or changed files fail. No PyPI promotion rebuilds the package.
`PYPI_PUBLISH_ENABLED=true` remains required; set it only for the approved G5
release. Existing unchanged PyPI versions are selected by platform at G3 and
verified there without dispatch. Keep the candidate JSON as release evidence.
