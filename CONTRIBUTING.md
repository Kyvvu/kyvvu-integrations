# Contributing

Open a normal pull request here. Run the CI checks locally before requesting review. By contributing you accept [the CLA](CLA.md), copied from the manifests contribution agreement.

Follow CODE_OF_CONDUCT.md. Report vulnerabilities using SECURITY.md.

Use Python 3.13 and uv 0.12.5 (`.python-version` and CI pin these versions).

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
at release it switches to PyPI. The newest PyPI engine job is advisory until
then. The required checks use the pinned engine.

An operator must create the Actions secret `PLATFORM_READ_KEY`: a read-only
fine-grained token with Contents read permission on the pinned source repository.
CI supplies it through `scripts/git-askpass.sh` only when Git requests credentials.
Do not put credentials in the source URL or lockfile. Fork pull requests cannot
read this secret; a maintainer must run their checks in a trusted branch after
review. The publishing workflow builds packages without resolving the private
runtime dependency. Configure the PyPI/TestPyPI environments and trusted
publishers before the first tag release.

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
