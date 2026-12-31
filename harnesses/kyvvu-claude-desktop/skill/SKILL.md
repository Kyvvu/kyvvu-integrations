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
through a Claude plugin that the user adds to their account. It logs and does not
block. You cannot add the plugin for the user: they upload two files in Claude.

## 1. Install the build command

```sh
uv pip install kyvvu-claude-desktop==0.1.0
```

## 2. Build the two files

Get an API key with `kyvvu connect` (install it with `pip install kyvvu-cli`), or
create one on the platform and limit it to the agent `claude-desktop`. Never put an API key in source
code, prompts, traces or committed files; use the environment variable `KV_API_KEY`.

```sh
kyvvu-claude-desktop key --output kyvvu-key.zip
```

The README of the package describes how to build `kyvvu.zip`, the plugin itself.

## 3. Ask the user to upload them

In Claude: Customize, Plugins, Add, Upload plugin. First `kyvvu.zip`, then
`kyvvu-key.zip`. The key file belongs to one user and must not be shared.

## 4. Check

The offline example replays a short conversation and prints the logged steps:

```sh
uv run --no-sync --directory harnesses/kyvvu-claude-desktop python examples/offline.py
```

The repository's tests:

```sh
uv run --no-sync --directory harnesses/kyvvu-claude-desktop pytest tests/ -q
```

## What to tell the user

- A conversation is logged from the first moment that Claude uses a tool.
- Whether the content of messages and results is sent is a setting of the agent
  on the platform.
