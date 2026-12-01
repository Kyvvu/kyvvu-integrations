# AAG conformance

The integrations use the engine's public checker and the pinned engine source files in
`conformance/aag/pin.json` and `conformance/aag/allowed_differences.yaml`.

```python
from conformance.aag import check_batches
check_batches(batches)
```

Each package conftest.py adds the repository root to sys.path. This includes
kyvvu-crewai in the shared workspace. The test extras install jsonschema and
PyYAML for the contract checks.

`conformance/__init__.py` resolves these imports to the source commit declared
in the root uv source table. No schema, vocabulary, checker or policy case is
copied into this repository. Run `uv sync --all-packages --all-extras` first.
The suite verifies the checkout's Git commit before reading it. For an alternate
cache location set `UV_CACHE_DIR`, or set `KYVVU_ENGINE_SOURCE` to an explicit
checkout of the exact pin. Candidate engine wheels are checked against this
same reviewed corpus, rather than silently changing the expected cases.
