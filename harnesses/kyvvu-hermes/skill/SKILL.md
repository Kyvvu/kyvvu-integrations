---
name: hermes
description: "Add Kyvvu to Hermes Agent itself, so every tool call Hermes makes is checked against policies before it runs. Use when the user runs Hermes Agent (the `hermes` command, a `~/.hermes` directory) and asks to govern, secure or monitor it with Kyvvu. This governs the Hermes harness, not an agent you build in this project."
kind: harness
harness: Hermes Agent
recognition:
  files:
  - .hermes/config.yaml
  commands:
  - hermes
  patterns:
  - pre_tool_call
  - hermes_agent.plugins
---

# Add Kyvvu to Hermes Agent

Hermes Agent is a harness you run, not an agent you write. Kyvvu connects
through a Hermes plugin: before each tool call the plugin asks a `kyvvu-serve`
sidecar, which checks the call against the policies and the history of the
session. Hermes' code is not changed and no fork is needed. Change only what is
needed to connect Kyvvu.

## 1. Install

`hermes --version` must show 1.0.7 or newer, up to and including 1.1; Hermes 0.x is
not supported.
`kyvvu-hermes` is not on PyPI yet, so install it from source. Use an environment of
its own and not Hermes' Python environment, because Hermes pins its dependencies to
exact versions. On a user's machine, use `uv tool install` with the address below: it
makes that environment. Inside an environment that you made yourself, run:

```sh
uv pip install "kyvvu-hermes @ git+https://github.com/Kyvvu/kyvvu-integrations.git#subdirectory=harnesses/kyvvu-hermes"
```

## 2. Connect locally

```sh
kyvvu-hermes setup --local
```

This copies the plugin to `~/.hermes/plugins/kyvvu`, adds `kyvvu` to
`plugins.enabled` in `~/.hermes/config.yaml`, and enforces the packaged Hermes
Safety manifest without an account. Pass `--hermes-home` when Hermes' home is
elsewhere, and `--manifest` to enforce your own manifest. Hermes loads plugins
when a session starts, so start a new session.

## 3. Show a blocked step

The offline example replays Hermes' hook protocol against a local sidecar. It
allows one terminal command and blocks another before its body runs:

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes python examples/offline.py
```

In a real session, ask Hermes to force-push to main in a scratch repository
without a remote. The tool result reads
`[kyvvu] blocked by policy: No force push to main or master`.

## 4. Connect to the platform

Install the platform command separately with `pip install kyvvu-cli`.
`kyvvu connect` gets an API key and writes it to `.env`; see
https://docs.kyvvu.com/getting-started/connect/. Never put an API key in source
code, prompts, traces or committed files; use environment variables and a
private `.env`.

```sh
kyvvu-hermes setup --api-key "$KV_API_KEY"
```

Setup registers the Hermes install as an agent. Registration assigns no
manifest: assign one to the agent on the platform. Until then the steps are
recorded and nothing is blocked.

## 5. Check

```sh
kyvvu-hermes status
```

It is working when the plugin is reported as installed and enabled and, after
one Hermes tool call, the process is reported as running. The repository's
tests:

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes pytest tests/ -q
```

## What to tell the user

- When the Kyvvu process does not answer, tool calls run unchecked. Offer
  `kyvvu-hermes setup --fail-mode closed`, which blocks them instead.
- Sessions started with `--safe-mode` or `--ignore-user-config` load no user
  plugins and are not checked.
- Model calls are recorded after they happened and cannot be blocked.
- `kyvvu-hermes uninstall` removes the plugin and restores `config.yaml`.
