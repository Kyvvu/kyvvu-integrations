---
name: acs
description: Add Kyvvu policy enforcement to OWASP Agent Control Standard projects;
  prove a local block before connecting to the platform.
kind: agent
agent: OWASP Agent Control Standard
recognition:
  dependencies:
  - kyvvu-acs
  files:
  - .acs
  patterns:
  - acs_version
  - handshake/hello
  - steps/toolCallRequest
---

# Add Kyvvu to OWASP Agent Control Standard

## Recognise the project

Look for ACS JSON-RPC envelopes with `acs_version`, `handshake/hello` and
`steps/toolCallRequest`, or a harness configured with a Guardian endpoint. ACS is a
protocol: confirm that the host emits its hooks and enforces the returned decision.

## Install

Install the PyPI release package in the project environment. The version below is the
release version; until publication it may not be available on PyPI.

```sh
uv pip install kyvvu-acs==1.0.1
```

## Make the first local step block

Run the Guardian and point the ACS-capable host at `http://127.0.0.1:8787/acs`. With no
configured key, serve uses the packaged `kyvvu_acs/manifests/acs-guardian.yaml`. Start
with a clean integration configuration and no `KV_API_KEY`. The unsigned option below is
for a trusted local reference client; configure HMAC signing for other deployments.

```sh
kyvvu-acs serve --allow-unsigned
```

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory agents/kyvvu-acs python examples/offline.py
uv run --no-sync --directory agents/kyvvu-acs pytest tests/ -q
```

The example replays real hook messages locally. It prints `ALLOWED: ls -la` and
`BLOCKED: rm -rf / (body did not run)`. These strings are test payloads, never commands
to execute. The replay simulates the host respecting a deny; it does not prove that a
live host respects it.

## Move to the platform

Use the separately installed host CLI command `kyvvu connect` to obtain an agent API
key. Supply it through `KV_API_KEY` from your environment or secret manager. The default
API URL is `https://platform.kyvvu.com`. Registration does not assign a manifest: select
policies for the registered agent in the platform.

Pass the key to integration setup (the flag reads the environment value, not a literal
key):

```sh
kyvvu-acs setup --api-key "$KV_API_KEY"
```

Then start `kyvvu-acs serve --allow-unsigned` for the same trusted local reference host;
saved credentials select platform policies.

## Boundaries

Never add a dependency on or import `kyvvu-cli` inside this integration, including its
tests. The host CLI is optional operator tooling; integrations use the engine and expose
plain diagnostic data. Never put secrets in source code, manifests, example output or
committed settings. Do not copy the CLI credential file into an integration. Keep policy
evaluation before the action body and propagate a block instead of catching it and
continuing. The bundled manifest is a first enforcement check; review policies and host
event coverage for the real project.

For per-call approval use `step_requires_gate` with `gate_kind: human` and
`bind: action`. Governed requests record their host request ID as
`properties.call_id`; the matching human gate records `properties.approves`.
The engine compares those values, so interleaved requests cannot borrow a gate.
The host remains responsible for obtaining a human decision before execution.
