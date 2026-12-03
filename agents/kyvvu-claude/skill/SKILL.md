---
name: claude-code
description: Add Kyvvu policy enforcement to Claude Code projects; prove a local block
  before connecting to the platform.
kind: agent
agent: Claude Code
recognition:
  files:
  - CLAUDE.md
  - .claude/settings.json
  commands:
  - claude
  patterns:
  - PreToolUse
  - PostToolUse
---

# Add Kyvvu to Claude Code

## Recognise the project

Look for `CLAUDE.md`, `.claude/settings.json`, the `claude` command and Claude Code hook
configuration. Confirm that Claude Code is the host before editing its settings.

## Install

Install the PyPI release package in the project environment. The version below is the
release version; until publication it may not be available on PyPI.

```sh
uv pip install kyvvu-claude==2.0.0
```

## Check for other hooks first

Claude Code runs matching `PreToolUse` hooks in parallel, and any of them may
replace a tool call's input after Kyvvu has checked it; no hook sees the final
input before the call runs. Under enforcement, Kyvvu therefore denies tool calls
as unverifiable while any other `PreToolUse` or `PermissionRequest` handler is
configured and its matcher can match the current tool, or while hook settings
cannot be read. Nonmatching hooks do not prevent enforcement; unparseable
matchers count as matching. Before setup, look for such handlers in the user,
project and local settings, file-based managed settings, enabled/applicable
plugin files and inline/mixed hook arrays, and skill/subagent frontmatter.
Frontmatter definitions are conservatively considered active. Session
`--settings`, unregistered `--plugin-dir` plugins, and server/MDM/registry managed
settings are unsupported: the hook process cannot read or attest those sources.
Do not combine them with enforcement.
If any exist, tell the user that enforcement will deny tool calls until those
handlers are removed, or that monitor mode only observes.

## Make the first local step block

Run setup in the target project. Setup installs hooks; they forward events to a separate
`kyvvu-serve` process supplied by the engine. Restart the Claude Code session after
setup. Local setup selects the bundled Claude Code Safety manifest and requires no
account.

```sh
kyvvu-claude setup --local
```

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory agents/kyvvu-claude python examples/offline.py
uv run --no-sync --directory agents/kyvvu-claude pytest tests/ -q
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
kyvvu-claude setup --api-key "$KV_API_KEY"
```

Run platform setup without `--local`, then restart the Claude Code session. Setup
registers the agent and saves its own configuration under `~/.kyvvu/integrations/claude-
code/`.

## Boundaries

Never add a dependency on or import `kyvvu-cli` inside this integration, including its
tests. The host CLI is optional operator tooling; integrations use the engine and expose
plain diagnostic data. Never put secrets in source code, manifests, example output or
committed settings. Do not copy the CLI credential file into an integration. Keep policy
evaluation before the action body and propagate a block instead of catching it and
continuing. The bundled manifest is a first enforcement check; review policies and host
event coverage for the real project.

Per-call human-gate policies should use `bind: action` and `gate_kind: human`.
Claude native prompts remain unverified annotations and cannot establish a
passed human policy gate. Because other `PreToolUse` hooks may replace arguments
after Kyvvu's check and the host exposes no final-dispatch hook to re-check them,
enforcement denies calls as unverifiable while such handlers are configured.
This harness integration reports `Tool input is unverifiable. Conflicting hooks: …`
and names the source path, plugin name and marketplace when applicable, event,
matcher and sanitized command (up to three handlers, then `+N more`). Unreadable
settings are named; task evidence retains the structured conflict list. Remove or
disable the named hook, narrow its matcher so it does not match this tool, or run
Kyvvu in monitor mode; then restart the Claude Code session. Use
`kyvvu-claude setup --repair` only for stale Kyvvu hooks.
