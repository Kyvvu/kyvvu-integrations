---
name: claude-desktop
description: "Log what Claude does in the Claude app (desktop, web and phone) to Kyvvu. Use when the user wants the conversations of their own Claude account in Kyvvu. For Claude Code in a terminal or editor, use the claude-code integration. This does not add Kyvvu to an agent you build in this project."
kind: harness
harness: Claude app
recognition:
  files:
  - .claude-plugin/plugin.json
  commands:
  - kyvvu-claude-desktop
  patterns:
  - remote_cowork
---

# Log the Claude app to Kyvvu

The Claude app is a harness the user runs, not an agent you write. Kyvvu connects
through a Claude plugin that the user adds to their account. It logs the
conversation and checks each tool call against the policies of the agent. You cannot add the plugin for the user: they upload one file in Claude.

## 1. Install the build command

```sh
uv pip install kyvvu-claude-desktop==0.1.0
```

## 2. Build the plugin

The user creates an API key on the platform, under Workspace, API keys. From a terminal,
`kyvvu connect` (install it with `pip install kyvvu-cli`) also creates one. Never put an API key in source
code, prompts, traces or committed files; use the environment variable `KV_API_KEY`.

```sh
kyvvu-claude-desktop plugin --wheel dist/kyvvu_claude_desktop-0.1.0-py3-none-any.whl
```

The README of the package describes how to build the wheel. The command writes `kyvvu.zip`, which holds the key. It belongs to one user and must not be shared.

## 3. Ask the user to upload it

In Claude: Customize, Plugins, Add, Upload plugin.

## 4. Check

The offline example replays a short conversation with the example manifest:

```sh
uv run --no-sync --directory harnesses/kyvvu-claude-desktop python examples/offline.py
```

The repository's tests:

```sh
uv run --no-sync --directory harnesses/kyvvu-claude-desktop pytest tests/ -q
```

## What to tell the user

- A conversation is logged from the first moment that Claude uses a tool.
- Without a manifest nothing is blocked. With one, Claude asks the user at a warning or a
  required approval, and refuses a call that a policy blocks.
- Whether the content of messages and results is sent is a setting of the agent
  on the platform.
