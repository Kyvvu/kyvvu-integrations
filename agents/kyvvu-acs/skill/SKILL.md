---
name: acs
description: "Add Kyvvu to an agent that speaks the OWASP Agent Control Standard (ACS), so decision-eligible actions are checked before they run. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern an ACS agent with Kyvvu. Kyvvu runs the ACS Guardian that the harness calls through its ACS hooks."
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

# Add Kyvvu to an ACS agent

Kyvvu checks decision-eligible ACS hooks before the action runs, against the task history and a set of policies. Audit-only hooks record completed effects. An ACS agent is a harness you run: Kyvvu is the ACS Guardian, `kyvvu-acs serve`, which the harness calls over its ACS hooks before each action. The engine runs in the Guardian. Change only what is needed to connect Kyvvu.

## Recognise the project

Look for ACS JSON-RPC envelopes with `acs_version`, `handshake/hello` and
`steps/toolCallRequest`, or a harness configured with a Guardian endpoint. ACS is a
protocol: confirm that the host emits its hooks and enforces the returned decision.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-acs==1.0.1
```

## 2. Connect

Start the Guardian with a policy source, then point your ACS harness at its URL. Without an API key, pass a local manifest; with an API key and agent key the Guardian fetches the agent's policies from the platform.

```sh
kyvvu-acs serve --policy-file my-policies.yaml --allow-unsigned
```

The Guardian listens for ACS pre-action checks and answers `allow`, `ask` or `deny`; warnings travel with `allow` before the harness runs the action. Point the harness at its URL (for example `http://127.0.0.1:8787/acs`). `--allow-unsigned` accepts requests without request signing; drop it once signing is configured. Never put an API key in source code, prompts, traces or committed files.

## 3. What Kyvvu sees

The ACS template maps supported methods to `task.*` boundaries or `step.*` operations. Decision-eligible hooks are checked before execution; audit-only hooks record completed effects. To see the mapping, and to add an overlay that declares what an action does so a policy can act on it, see the [ACS integration](https://docs.kyvvu.com/integrations/acs/). Four lifecycle methods carry no behavior and are ignored.

## 4. Show a blocked step

Run the Guardian and point the ACS-capable host at `http://127.0.0.1:8787/acs`. With no
configured key, serve uses the packaged `kyvvu_acs/manifests/acs-guardian.yaml`. Start
with a clean integration configuration and no `KV_API_KEY`. The unsigned option below is
for a trusted local reference client; configure HMAC signing for other deployments.

```sh
kyvvu-acs serve --allow-unsigned
```

With a policy that blocks sending personal data to an outside address, have the agent read a customer and then send the summary out. The Guardian finds the earlier read in the task history, the policy fails, and it returns deny for the send, so the harness does not run the action; a gate-only block asks only with `--ask` and a harness that actually prompts a human. Other blocks deny.

## 5. Check

Run the Guardian against the bundled mock harness and read its output:

From this package checkout, run `python harness/mock_harness.py --url http://127.0.0.1:8787/acs --scenario full` against the local Guardian.

It is working when the Guardian's output shows the policies were loaded (a count greater than zero) and shows one action it denied, with the policy that denied it. `kyvvu doctor` reports the Guardian too when the CLI shares its environment.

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

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.
