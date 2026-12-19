# __name__

This skeleton contains placeholders, not a working harness integration. Follow
the [factory guide](../../README.md) and replace all `__tokens__` before use.

Fill in:

- `integration.yaml`: harness display name, supported upstream versions and
  recognition hints; keep `certified: false` until certification is earned.
- `__module__/cli.py`: idempotent setup, restoring uninstall, private integration
  configuration and launch of `kyvvu-serve`.
- `__module__/mapper.py`: real hook capture and forwarding to the server, returning
  its allow/ask/deny decision before the upstream action runs.
- `__module__/templates/`, `manifests/` and `events/`: complete mappings, a blocking
  example manifest, upstream event catalogue and captured replay evidence.
- `tests/`: implement `replay`, `config` and `register`, enable the shared suite,
  and add native enforcement tests and `verification.yaml` selections.
- `examples/offline.py`: exercise the real hook protocol locally with an allowed
  operation and a blocked operation whose body never runs.
- `docs/index.md`, `skill/SKILL.md`, this README and `CHANGELOG.md`: installation,
  coverage, limitations and usage. Replace `LICENSE` with the full Apache-2.0 text
  matching `pyproject.toml` before publishing.

The factory guide documents the test callables and `create_app` for offline HTTP
tests. Run its package checks and generate coverage/status before requesting review.
