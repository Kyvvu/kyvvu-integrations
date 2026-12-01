# AAG conformance

The integrations use the engine's public checker and the pinned files in
`conformance/aag/pin.json` and `conformance/aag/allowed_differences.yaml`.

```python
from conformance.aag import check_batches
check_batches(batches)
```

Each package conftest.py adds the repository root to sys.path. This includes
kyvvu-crewai in the shared workspace. The test extras install jsonschema and
PyYAML for the contract checks.
