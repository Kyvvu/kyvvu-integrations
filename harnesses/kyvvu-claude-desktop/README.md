# kyvvu-claude-desktop

<!-- BEGIN GENERATED STATUS -->
<!-- END GENERATED STATUS -->

Kyvvu for the Claude app on desktop, web and phone. It logs what Claude does in
your conversations: your messages, Claude's answers, tool calls with their
results, and model calls. It also checks each tool
call against the policies that you assign to the agent.

For Claude Code in a terminal or editor, use
[kyvvu-claude](https://github.com/Kyvvu/kyvvu-integrations/tree/main/harnesses/kyvvu-claude).

- [Install](#install)
- [What is logged](#what-is-logged)
- [Change what a step means](#change-what-a-step-means)
- [How it works](#how-it-works)
- [When nothing is logged](#when-nothing-is-logged)

## Install

You upload one file to your Claude account, once. It works in every new
conversation, on every device.

1. On the [Kyvvu platform](https://platform.kyvvu.com), create an API key under **Workspace**, **API keys**.
2. Build the plugin in a clone of this repository. The second command asks for the key and puts it in `kyvvu.zip`.

   ```sh
   uv build --wheel --package kyvvu-claude-desktop --out-dir dist
   uv run --package kyvvu-claude-desktop kyvvu-claude-desktop plugin --wheel dist/kyvvu_claude_desktop-0.1.0-py3-none-any.whl
   ```

3. In Claude, open **Customize**, **Plugins**, **Add**, **Upload plugin**, and upload `kyvvu.zip`.
4. Start a new conversation and ask something that needs a tool, such as "list the files in your folder".

`kyvvu.zip` holds your API key, so do not share it. The first conversation registers
the agent `claude-desktop` with this key.

The conversation appears on the platform under the agent `claude-desktop` when Claude has answered.

## What is logged

One message of yours and the answer to it are one task. All tasks of a conversation
have the same `conversation` property.

Claude can go on after an answer, for example to save its memory. That is a task of its
own, with `background: true`. It ends when Claude has been quiet for 30 seconds.

The first message of a scheduled task has `counterpart.kind: trigger`, because nobody typed it.
Every other message has `counterpart.kind: user`.

| Part of a conversation | Logged |
|---|---|
| Tool calls, with result, error or refusal | Yes |
| Your messages, without what the app adds to them; that is in `app_context` | Yes |
| What Claude writes, between tool calls and as the answer | Yes |
| Messages from before the first tool call | Afterwards, when Claude Code provides the transcript |
| Model calls | When Claude Code provides the transcript |
| A conversation in which Claude uses no tool | No, because Claude loads no plugin in it |

By default the platform receives which kinds of steps were taken and when, without
content. Commands, messages, results, the names of connectors and the `conversation`
property are then left out. To see them, switch on the content of steps for the agent on the platform. Everybody in your workspace can then read them.

## Policies

Without a manifest, everything is logged and nothing is blocked. When you assign a
manifest to the agent `claude-desktop` on the platform, Kyvvu checks each tool call
before it runs:

| Result of the check | What happens |
|---|---|
| Allowed | The call runs. |
| Warning (`severity: low`, `medium` or `high`) | Claude asks you, and shows the name of the policy. |
| Block, and a human approval is all that is missing (`step_requires_gate`) | Claude asks you, and shows the name of the policy. |
| Any other block (`severity: critical`) | The call does not run. Claude reads which policy blocked it, and goes on. |

Your answer is logged as a `step.gate`, with the call and the policies that it is about.
An approval also counts for the rest of the turn in policies without `bind: action`.
A policy looks back to the start of the turn, not to the start of the conversation.

An open conversation follows a change of manifest within about five minutes.

`--fail-mode` of the `plugin` command decides about calls that cannot be checked, because
the Kyvvu process does not answer or the policies cannot be loaded. `open` lets them run
and is the default. `closed` refuses them, also when you have no manifest.

To use policies without the platform, set `policy_file` in
`~/.kyvvu/integrations/claude-desktop/config.json` to the path of a manifest.

## Change what a step means

The [behavior template](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/templates/claude-desktop.template.yaml)
turns each event into a step. A tool that it does not know is logged as
`step.unknown`. To add or change a rule, write it in a file of your own:

```yaml
name: my-claude-rules
format_version: 2
rules:
  - id: invoices
    match: {tool_name: mcp__Books__list_invoices}
    behavior:
      kind: step.resource
      verb: GET
      properties: {target: {resource_type: invoice}, data: {classification: financial}}
```

Your rules are tried first. The rest of the template stays in use. Pass the file with
`kyvvu-claude-desktop setup --template-file my-rules.yaml`.

## How it works

Claude runs the tools of a conversation in Claude Code, on a machine of Anthropic or
in a virtual machine on your computer. The plugin is loaded there.

| Part | What it does |
|---|---|
| [`hook.py`](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/plugin/hooks/hook.py) | Sends each hook event to the Kyvvu process. At the start of a conversation it installs this package and starts that process. |
| [`sessions.py`](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/sessions.py) | Decides when a task starts and ends, hands every event to the engine, and gives its verdict to Claude. |
| [Behavior template](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/templates/claude-desktop.template.yaml) | Gives each event its meaning. |
| `kyvvu-engine` | Checks the policies, holds the task and its steps, and sends them. |

A task is one turn because the engine sends a task when it ends, and the machine of a
conversation can disappear without notice.

## When something is missing

Kyvvu waits at the end of each turn until the platform has the log of that turn. When a
log does not arrive, the conversation shows a message the next time it continues.
`~/.kyvvu/integrations/claude-desktop/venv/bin/kyvvu-claude-desktop status` shows the number
of lost reports, and `run/serve.log` in the same folder has the time of every event, task and
failure, without content. You can ask Claude to show both.

## When nothing is logged

When the start fails, the conversation shows
`[kyvvu] this conversation is not logged` with the reason. You can also ask Claude to
show `~/.kyvvu/integrations/claude-desktop/hook.log`.

When you build the plugin with `--local`, it holds no API key and the log stays on the machine of the conversation, in
`~/.kyvvu/integrations/claude-desktop/trace.jsonl`.
