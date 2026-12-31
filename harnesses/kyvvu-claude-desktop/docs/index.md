# Claude app

<!-- BEGIN GENERATED STATUS -->
<!-- END GENERATED STATUS -->

## What it is

`kyvvu-claude-desktop` logs conversations in the Claude app on desktop, web and phone:
messages, tool calls and model calls. It is a harness integration. A Claude plugin
sends the hook events to a `kyvvu-serve` process next to the conversation. This
version logs and does not block.

## Install

Create an API key on the Kyvvu platform, build the plugin with that key, and upload
it in Claude under Customize, Plugins, Add, Upload plugin. The
[README](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude-desktop/README.md)
has the commands.

## Example

```sh
uv run --no-sync --directory harnesses/kyvvu-claude-desktop python examples/offline.py
```

The example replays one turn through the packaged hook and prints the logged steps.
It needs no account.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| PreToolUse | `shell` → step.exec | Captured |
| SessionStart | Ignored: Starts the Kyvvu process; its fields are recorded in the turn_start of each turn. | Starts the Kyvvu process; its fields are recorded in the turn_start of each turn. |
| Setup | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| InstructionsLoaded | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| UserPromptSubmit | `user_message` → step.message GET | Captured |
| UserPromptExpansion | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| PreSkillShellCommand | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| MessageDisplay | Ignored: Text between tool calls is in the model call from the transcript, when there is one. | Text between tool calls is in the model call from the transcript, when there is one. |
| PermissionRequest | Ignored: The integration does not ask for approvals; a refusal arrives as PermissionDenied. | The integration does not ask for approvals; a refusal arrives as PermissionDenied. |
| PostToolUse | `shell_write` → step.exec; `shell` → step.exec; `browser_script` → step.exec; `skill` → step.exec; `read_file` → step.resource GET; `write_file` → step.resource POST; `edit_file` → step.resource PATCH; `edit_notebook` → step.resource PATCH; `find_files` → step.resource GET; `search_files` → step.resource GET; `device_files` → step.resource {{ device_verb }}; `desktop_control` → step.resource {{ desktop_verb }}; `web_fetch` → step.resource GET; `web_search` → step.resource GET; `browser_open` → step.resource GET; `browser_read` → step.resource GET; `browser_act` → step.resource POST; `show_user` → step.message POST; `show_card` → step.message POST; `ask_user` → step.gate; `ask_permission` → step.gate; `start_agent` → step.self POST; `message_agent` → step.message POST; `memory` → step.resource {{ mcp_verb }}; `past_conversations` → step.resource GET; `scheduled_task` → step.self {{ schedule_verb }}; `own_state_read` → step.self GET; `own_state_change` → step.self POST; `connector_resource` → step.resource GET; `connector` → step.resource {{ mcp_verb }}; `unknown` → step.unknown | Captured |
| PostToolUseFailure | `shell` → step.exec | Captured |
| PostToolBatch | Ignored: Each call in the batch is reported by its own event. | Each call in the batch is reported by its own event. |
| PermissionDenied | `connector` → step.resource {{ mcp_verb }} | Captured |
| Notification | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| SubagentStart | Ignored: The Agent tool call records that a subagent starts. | The Agent tool call records that a subagent starts. |
| SubagentStop | Ignored: The result of the Agent tool call records what the subagent answered. | The result of the Agent tool call records what the subagent answered. |
| TaskCreated | Ignored: The TaskCreate tool call records it. | The TaskCreate tool call records it. |
| TaskCompleted | Ignored: The TaskUpdate tool call records it. | The TaskUpdate tool call records it. |
| Stop | `answer` → step.message POST | Captured |
| StopFailure | Ignored: Closes the open task, see turn_failed. | Closes the open task, see turn_failed. |
| Interrupt | Ignored: Closes the open task, see turn_end. | Closes the open task, see turn_end. |
| TeammateIdle | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| ConfigChange | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| CwdChanged | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| DirectoryAdded | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| FileChanged | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| WorktreeCreate | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| WorktreeRemove | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| PreCompact | Ignored: Compaction does not change what was recorded. | Compaction does not change what was recorded. |
| PostCompact | Ignored: Compaction does not change what was recorded. | Compaction does not change what was recorded. |
| PreModelSwitch | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| PostModelSwitch | Ignored: It says nothing about what Claude did in the conversation; the plugin does not register this event. | It says nothing about what Claude did in the conversation; the plugin does not register this event. |
| SessionEnd | Ignored: Closes the open task, see turn_end. | Closes the open task, see turn_end. |
| Elicitation | Ignored: A question from a connector; the connector call and its result are recorded. | A question from a connector; the connector call and its result are recorded. |
| ElicitationResult | Ignored: A question from a connector; the connector call and its result are recorded. | A question from a connector; the connector call and its result are recorded. |
| turn_start | `turn_start` → task.start | Captured |
| turn_end | `turn_end` → task.end | Captured |
| turn_failed | `turn_failed` → task.error | Captured |
| unmapped | `unmapped` → step.unknown | Captured |
| transcript/user_message | `earlier_user_message` → step.message GET | Captured |
| transcript/model_call | `model_call` → step.model | Captured |

Catalogue sources:
- [Claude Code hooks reference snapshot 2026-12-31; tool names from the Claude app on the same date](https://code.claude.com/docs/en/hooks)

<!-- END GENERATED COVERAGE -->

## Version support

The integration uses the hook events of Claude Code 2.1.328 or newer, which the
Claude app runs. The names of the app's own tools are from 31 December 2026.

## Known limitations

### AAG action kinds and verbs never emitted

`step.credential` is never emitted. `task.idle` is only recorded by the engine, when
the process stops during a turn.

### Captured but ignored events and reasons

`SessionStart` records no step, because a task starts with a message or a tool call.
The coverage table gives the reason for each other event.

### Operations with no event

- A conversation in which Claude uses no tool loads no plugin and is not logged.
- What happens inside a connector or a shell command is not seen, only the call and its result.
- Model calls and the messages from before the first tool call come from the
  transcript. Without a transcript they are missing.
- A turn is sent when it ends. When the machine disappears during a turn, that turn is lost.

### Decisions that cannot be enforced and fallback behavior

This version returns no decision to Claude. A policy that refuses a call is recorded:
the trace holds the refused step, and the call that ran as a step whose id ends in
`.executed`. Warnings are recorded and not shown. When the Kyvvu process does not
answer, Claude continues.
