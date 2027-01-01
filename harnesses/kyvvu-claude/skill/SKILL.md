---
name: claude-code
description: "Add Kyvvu to Claude Code itself, so every tool call Claude Code makes is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern Claude Code with Kyvvu. This governs the Claude Code harness, not an agent you build in this project."
kind: harness
harness: Claude Code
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

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-claude==2.1.2
```

## 2. Connect

Run the setup command from the project you want governed. It installs the hooks into `~/.claude/settings.json` (or the project's `.claude/settings.json` with `hooks install --project`) and saves the configuration.

```sh
kyvvu-claude setup
```

Setup asks only for an API key, or nothing with `KV_API_KEY` set or `--local`. With `--local` it enforces the bundled Claude Code Safety manifest; `--manifest` selects your own local manifest. Never put an API key in source code, prompts, traces or committed files; use environment variables and a private `.env`.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/. Setup does not read `.env`: run `uv run --no-project --env-file .env kyvvu-claude setup`.

When another `PreToolUse` or `PermissionRequest` hook can match a tool, Kyvvu denies the call and names the hook; see [Enforcement](https://docs.kyvvu.com/integrations/claude-code/#enforcement).

## 3. What Kyvvu sees

Claude Code's `PreToolUse` hook sends each tool call to the sidecar, which maps it to a behavior through the Claude Code template and checks it before the tool runs. The [Claude Code integration](https://docs.kyvvu.com/integrations/claude-code/) lists the template mapping. To check the hook configuration:

```sh
kyvvu-claude status
```

Model calls are read from the session transcript and recorded as `step.model` with model metadata, usage and proposed tool names. They are observed after execution and cannot be blocked. Tool calls are checked before execution.

## 4. Show a blocked step

```sh
kyvvu-claude setup --local
```

With the bundled local manifest, use a harmless synthetic secret-file read and a proposed outbound write to exercise the secret-taint policy; never send real secrets. The sidecar finds the earlier read in the task history, the policy fails, and the `PreToolUse` hook returns a deny decision, so Claude Code does not run the tool.

See the [claude-code integration](https://docs.kyvvu.com/integrations/claude-code/#enforcement) for approval, block recovery and input enforcement.

## 5. Check

```sh
kyvvu-claude status
```

It is working when the status shows the policies were loaded (a count greater than zero) and every hook event is wired. Then drive Claude Code once and confirm one tool call was denied, with the policy that denied it. `kyvvu-claude report` replays past sessions and shows what the manifest would have denied.
