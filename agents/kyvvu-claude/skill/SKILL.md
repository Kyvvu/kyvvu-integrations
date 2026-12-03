---
name: claude-code
description: "Add Kyvvu to Claude Code itself, so every tool call Claude Code makes is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern Claude Code with Kyvvu. This governs the Claude Code harness, not an agent you build in this project."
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

Kyvvu checks Claude Code's governed tool calls before they run, against the task history and a set of policies. Model calls are recorded from the transcript after execution. Claude Code is a harness you run, not an agent you write: Kyvvu connects through Claude Code's hooks, which call a `kyvvu-serve` sidecar before each tool runs. Change only what is needed to connect Kyvvu.

## Recognise the project

Look for `CLAUDE.md`, `.claude/settings.json`, the `claude` command and Claude Code hook
configuration. Confirm that Claude Code is the host before editing its settings.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-claude==2.0.0
```

## 2. Connect

Run the setup command from the project you want governed. It installs the hooks into `~/.claude/settings.json` (or the project's `.claude/settings.json` with `hooks install --project`) and saves the configuration.

```sh
kyvvu-claude setup
```

Setup asks only for an API key, or nothing with `KV_API_KEY` set or `--local`. With `--local` it enforces the bundled Claude Code Safety manifest; `--manifest` selects your own local manifest. Never put an API key in source code, prompts, traces or committed files; use environment variables and a private `.env`.

Confirm the hooks are wired:

```sh
kyvvu-claude status
```

It shows the configuration, the policy count, and whether every hook event is wired.

## 3. What Kyvvu sees

Claude Code's `PreToolUse` hook sends each tool call to the sidecar, which maps it to a behavior through the Claude Code template and checks it before the tool runs. The [Claude Code integration](https://docs.kyvvu.com/integrations/claude-code/) lists the template mapping. To check the hook configuration:

```sh
kyvvu-claude status
```

Model calls are read from the session transcript and recorded as `step.model` with model metadata, usage and proposed tool names. They are observed after execution and cannot be blocked. Tool calls are checked before execution.

## 4. Show a blocked step

Run setup in the target project. Setup installs hooks; they forward events to a separate
`kyvvu-serve` process supplied by the engine. Restart the Claude Code session after
setup. Local setup selects the bundled Claude Code Safety manifest and requires no
account.

```sh
kyvvu-claude setup --local
```

With the bundled local manifest, use a harmless synthetic secret-file read and a proposed outbound write to exercise the secret-taint policy; never send real secrets. The sidecar finds the earlier read in the task history, the policy fails, and the `PreToolUse` hook returns a deny decision, so Claude Code does not run the tool.

## 5. Check

```sh
kyvvu-claude status
```

It is working when the status shows the policies were loaded (a count greater than zero) and every hook event is wired. Then drive Claude Code once and confirm one tool call was denied, with the policy that denied it. `kyvvu-claude report` replays past sessions and shows what the manifest would have denied.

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
Remove them to resume enforcement; repair hooks that point at an older Kyvvu
installation with `kyvvu-claude setup --repair`.

## Enforcement

Matching [PreToolUse hooks run in parallel](https://code.claude.com/docs/en/hooks#configuration),
and [updatedInput replaces the entire input](https://code.claude.com/docs/en/hooks#pretooluse-decision-control).
Enforcement therefore denies calls as **unverifiable** when any foreign
`PreToolUse` or `PermissionRequest` handler can match the current tool, or hook
settings cannot be inspected. A matcher that cannot match this tool does not
prevent enforcement; unparseable matchers are treated as matching.
The check runs on every call and redelivery across user, project, repository
and main-checkout settings, file-based managed settings and drop-ins, enabled
plugins applicable to this project (including inline and mixed manifest hook
arrays and registered marketplace entries), and skill/subagent frontmatter. Frontmatter definitions are conservatively
considered active because hook payloads do not identify the loaded definitions.
Remove applicable foreign handlers to resume enforcement.
The denial names each conflicting hook: `Tool input is unverifiable. Conflicting hooks: …`
with the settings file or plugin (and marketplace), event, matcher and redacted
command, up to three handlers and then `+N more`. Unreadable settings files are
named under `Unreadable hook settings: …`. Task evidence keeps the full list in
`properties.conflicting_hooks`. To proceed, remove or disable the named hook or
narrow its matcher so it does not match this tool, fix an unreadable settings
file, or run Kyvvu in monitor mode; then restart the Claude Code session. Use
`kyvvu-claude setup --repair` only for stale Kyvvu hooks.
Only the current installed Kyvvu hook executable is trusted; a matching filename
is insufficient. Repair hooks pointing at older installations with
`kyvvu-claude setup --repair`. Monitor mode observes only.

This contract assumes trusted, stable hook configuration and the installed
Kyvvu executable. Session `--settings`, unregistered `--plugin-dir` plugins,
server/MDM/registry managed settings, programmatically injected hooks, and mods
absent from discoverable files are unsupported enforcement configurations: the
hook process cannot read or attest them. Do not combine them with enforcement. Settings inspection cannot
prevent a concurrent configuration writer. There is no documented final-dispatch command
hook for this integration or guaranteed last writer. `PermissionRequest` is conditional and can
itself replace input; [PostToolUse](https://code.claude.com/docs/en/hooks#posttooluse)
sees the executed input only after effects have occurred.

Native permission responses are never authenticated Kyvvu approvals. An offered
ask and any subsequent execution produce `agent_native_unverified` annotations
without `output.decision`; they cannot satisfy a human gate, including
`bind: action`. There is no separate Kyvvu approval API in this package.

A hard policy denial is retained by the session sidecar: even if Claude
recovers and finishes its response, session closure records `task.error`.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.

Hook matchers follow [Claude Code's documented matcher contract](https://code.claude.com/docs/en/hooks#matcher-patterns):
plain tool names and comma/pipe lists match exactly with optional surrounding whitespace;
`*`, empty and omitted matchers apply to every tool. The supported regex subset uses
unanchored matching; `^` and `$` anchor explicitly. Syntax whose JavaScript meaning
cannot be established conservatively counts as matching.
Enabled installed plugins require a readable marketplace entry, resolved through
`plugins/known_marketplaces.json` or the default `plugins/marketplaces/<name>` cache.
Marketplace inline hooks and referenced skill/agent definitions are inspected alongside
installed components. Conflicting or overridden manifest hooks are conservatively retained
in the inventory. Missing, unreadable or unsupported entry definitions make input unverifiable.
See [marketplace and manifest merging](https://code.claude.com/docs/en/plugins/manifest-reference#marketplace-entries-and-the-manifest).

Claude rejects oversized raw tool inputs before template classification so the hook can retain the denial within its deadline and close recovered tasks with `task.error`.

## Uninstall

Remove hooks while the package is still installed. If hooks refer to an older
installation, first run `kyvvu-claude setup --repair` from each affected project.
Then remove the user hooks and any project hooks before uninstalling the package:

```bash
kyvvu-claude uninstall
kyvvu-claude uninstall --project
uv tool uninstall kyvvu-claude
```

Run the project command from each project where hooks were installed. For a pip
installation, use `pip uninstall kyvvu-claude` for the final command.
After the package is removed, its diagnostics and repair commands are unavailable;
the platform CLI cannot diagnose dangling Claude hook commands without the plugin.
If already uninstalled, reinstall the package to repair/remove hooks, or remove
its hook commands from the affected Claude Code settings files manually.
