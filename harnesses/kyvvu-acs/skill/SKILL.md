---
name: acs
description: "Add Kyvvu to an agent that speaks the OWASP Agent Control Standard (ACS), so decision-eligible actions are checked before they run. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern an ACS agent with Kyvvu. Kyvvu runs the ACS Guardian that the harness calls through its ACS hooks."
kind: harness
harness: OWASP Agent Control Standard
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

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-acs==1.0.2
```

## 2. Connect

Start the Guardian with a policy source, then point your ACS harness at its URL. Without an API key, pass a local manifest; with an API key and agent key the Guardian fetches the agent's policies from the platform.

```sh
kyvvu-acs serve --policy-file my-policies.yaml --allow-unsigned
```

The Guardian listens for ACS pre-action checks and answers `allow`, `ask` or `deny`; warnings travel with `allow` before the harness runs the action. Point the harness at its URL (for example `http://127.0.0.1:8787/acs`). `--allow-unsigned` accepts requests without request signing; drop it once signing is configured. Never put an API key in source code, prompts, traces or committed files.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/.

```sh
kyvvu-acs setup --api-key "$KV_API_KEY"
```

## 3. What Kyvvu sees

The ACS template maps supported methods to `task.*` boundaries or `step.*` operations. Decision-eligible hooks are checked before execution; audit-only hooks record completed effects. To see the mapping, and to add an overlay that declares what an action does so a policy can act on it, see the [ACS integration](https://docs.kyvvu.com/integrations/acs/). Four lifecycle methods carry no behavior and are ignored.

## 4. Show a blocked step

```sh
kyvvu-acs serve --allow-unsigned
```

With a policy that blocks sending personal data to an outside address, have the agent read a customer and then send the summary out. The Guardian finds the earlier read in the task history, the policy fails, and it returns deny for the send, so the harness does not run the action.

See the [acs integration](https://docs.kyvvu.com/integrations/acs/#decisions) for approval, block recovery and input enforcement.

## 5. Check

Run the Guardian against the bundled mock harness and read its output:

From this package checkout, run `python harness/mock_harness.py --url http://127.0.0.1:8787/acs --scenario full` against the local Guardian.

It is working when the Guardian's output shows the policies were loaded (a count greater than zero) and shows one action it denied, with the policy that denied it. `kyvvu doctor` reports the Guardian too when the CLI shares its environment.
