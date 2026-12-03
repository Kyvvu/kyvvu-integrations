# Claude Code

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Governs Claude Code hooks through a separate kyvvu-serve process. The hook captures tool inputs, maps them with the behaviour template, and returns the engine decision.

## Install

```bash
pip install kyvvu-claude
```

For platform mode, pass only an API key to the integration configuration. The API URL defaults to `https://platform.kyvvu.com`; a stable machine/user agent key is derived and can be overridden. Registration uses PlatformClient.register_agent with integration metadata and assigns no manifest.

#### Uninstall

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

## Example

From this integration's source directory after installing its test extras:

```bash
python examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `ls -la`, and blocks `rm -rf /` before its body runs. Only the allowed operation appears in the returned execution list.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| PreToolUse | `bash_write_secret` → step.exec; `bash_write` → step.exec; `bash_secret` → step.exec; `bash` → step.exec; `skill` → step.exec; `read_secret` → step.resource GET; `read` → step.resource GET; `glob_secret` → step.resource GET; `glob` → step.resource GET; `grep_secret` → step.resource GET; `grep` → step.resource GET; `write_secret` → step.resource POST; `write` → step.resource POST; `edit_secret` → step.resource PATCH; `edit` → step.resource PATCH; `notebook_edit` → step.resource PATCH; `web_fetch` → step.resource GET; `web_search` → step.resource GET; `agent` → step.self POST; `send_message` → step.message POST; `tool_search` → step.self GET; `ask_user_question` → step.gate; `task_create` → step.self POST; `task_get` → step.self GET; `task_list` → step.self GET; `task_output` → step.self GET; `task_stop` → step.self POST; `task_update` → step.self PATCH; `enter_plan_mode` → step.self POST; `exit_plan_mode` → step.self POST; `enter_worktree` → step.self POST; `exit_worktree` → step.self POST; `cron_create` → step.self POST; `cron_delete` → step.self DELETE; `cron_list` → step.self GET; `list_mcp_resources` → step.resource GET; `read_mcp_resource` → step.resource GET; `mcp_dynamic` → step.resource {{ mcp_verb }}; `unknown` → step.unknown | Captured |
| SessionStart | `task_boundary` → {{ kind }} | Captured |
| Setup | Ignored: The installed hooks do not subscribe to Setup; it produces no governed action. | The installed hooks do not subscribe to Setup; it produces no governed action. |
| InstructionsLoaded | Ignored: The installed hooks do not subscribe to InstructionsLoaded; it produces no governed action. | The installed hooks do not subscribe to InstructionsLoaded; it produces no governed action. |
| UserPromptSubmit | Ignored: The installed hooks do not subscribe to UserPromptSubmit; it produces no governed action. | The installed hooks do not subscribe to UserPromptSubmit; it produces no governed action. |
| UserPromptExpansion | Ignored: The installed hooks do not subscribe to UserPromptExpansion; it produces no governed action. | The installed hooks do not subscribe to UserPromptExpansion; it produces no governed action. |
| PreSkillShellCommand | Ignored: The installed hooks do not subscribe to PreSkillShellCommand; it produces no governed action. | The installed hooks do not subscribe to PreSkillShellCommand; it produces no governed action. |
| MessageDisplay | Ignored: The installed hooks do not subscribe to MessageDisplay; it produces no governed action. | The installed hooks do not subscribe to MessageDisplay; it produces no governed action. |
| PermissionRequest | Ignored: The installed hooks do not subscribe to PermissionRequest; it produces no governed action. | The installed hooks do not subscribe to PermissionRequest; it produces no governed action. |
| PostToolUse | Ignored: Settles the pending PreToolUse action with its result; it creates no separate template context. | Settles the pending PreToolUse action with its result; it creates no separate template context. |
| PostToolUseFailure | Ignored: Settles the pending PreToolUse action with its failure; it creates no separate template context. | Settles the pending PreToolUse action with its failure; it creates no separate template context. |
| PostToolBatch | Ignored: The installed hooks do not subscribe to PostToolBatch; it produces no governed action. | The installed hooks do not subscribe to PostToolBatch; it produces no governed action. |
| PermissionDenied | Ignored: The installed hooks do not subscribe to PermissionDenied; it produces no governed action. | The installed hooks do not subscribe to PermissionDenied; it produces no governed action. |
| Notification | Ignored: The installed hooks do not subscribe to Notification; it produces no governed action. | The installed hooks do not subscribe to Notification; it produces no governed action. |
| SubagentStart | Ignored: Links the child to its parent spawn; it creates no separate template action. | Links the child to its parent spawn; it creates no separate template action. |
| SubagentStop | Ignored: Records session diagnostics only; it creates no separate template action. | Records session diagnostics only; it creates no separate template action. |
| TaskCreated | Ignored: The installed hooks do not subscribe to TaskCreated; it produces no governed action. | The installed hooks do not subscribe to TaskCreated; it produces no governed action. |
| TaskCompleted | Ignored: The installed hooks do not subscribe to TaskCompleted; it produces no governed action. | The installed hooks do not subscribe to TaskCompleted; it produces no governed action. |
| Stop | Ignored: The installed hooks do not subscribe to Stop; SessionEnd closes the task. | The installed hooks do not subscribe to Stop; SessionEnd closes the task. |
| StopFailure | Ignored: The installed hooks do not subscribe to StopFailure; it produces no governed action. | The installed hooks do not subscribe to StopFailure; it produces no governed action. |
| TeammateIdle | Ignored: The installed hooks do not subscribe to TeammateIdle; it produces no governed action. | The installed hooks do not subscribe to TeammateIdle; it produces no governed action. |
| ConfigChange | Ignored: The installed hooks do not subscribe to ConfigChange; it produces no governed action. | The installed hooks do not subscribe to ConfigChange; it produces no governed action. |
| CwdChanged | Ignored: The installed hooks do not subscribe to CwdChanged; it produces no governed action. | The installed hooks do not subscribe to CwdChanged; it produces no governed action. |
| DirectoryAdded | Ignored: The installed hooks do not subscribe to DirectoryAdded; it produces no governed action. | The installed hooks do not subscribe to DirectoryAdded; it produces no governed action. |
| FileChanged | Ignored: The installed hooks do not subscribe to FileChanged; it produces no governed action. | The installed hooks do not subscribe to FileChanged; it produces no governed action. |
| WorktreeCreate | Ignored: The installed hooks do not subscribe to WorktreeCreate; it produces no governed action. | The installed hooks do not subscribe to WorktreeCreate; it produces no governed action. |
| WorktreeRemove | Ignored: The installed hooks do not subscribe to WorktreeRemove; it produces no governed action. | The installed hooks do not subscribe to WorktreeRemove; it produces no governed action. |
| PreCompact | Ignored: The installed hooks do not subscribe to PreCompact; it produces no governed action. | The installed hooks do not subscribe to PreCompact; it produces no governed action. |
| PostCompact | Ignored: The installed hooks do not subscribe to PostCompact; it produces no governed action. | The installed hooks do not subscribe to PostCompact; it produces no governed action. |
| PreModelSwitch | Ignored: The installed hooks do not subscribe to PreModelSwitch; it produces no governed action. | The installed hooks do not subscribe to PreModelSwitch; it produces no governed action. |
| PostModelSwitch | Ignored: The installed hooks do not subscribe to PostModelSwitch; it produces no governed action. | The installed hooks do not subscribe to PostModelSwitch; it produces no governed action. |
| SessionEnd | `task_boundary` → {{ kind }} | Captured |
| Elicitation | Ignored: The installed hooks do not subscribe to Elicitation; it produces no governed action. | The installed hooks do not subscribe to Elicitation; it produces no governed action. |
| ElicitationResult | Ignored: The installed hooks do not subscribe to ElicitationResult; it produces no governed action. | The installed hooks do not subscribe to ElicitationResult; it produces no governed action. |
| transcript/llm_call | `llm_call` → step.model | Captured |
| native_gate | `native_gate` → step.gate | Captured |
| input_denial | `input_denial` → step.unknown | Captured |

Catalogue sources:
- [Claude Code hooks reference snapshot 2026-12-01; tool rules use PreToolUse payloads](https://code.claude.com/docs/en/hooks)

<!-- END GENERATED COVERAGE -->

## Version support

- claude-code: `>=2.0`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

The default template never emits resource DELETE or credential POST/PATCH/DELETE. It records AskUserQuestion as a gate, but answering an arbitrary question does not pass a policy gate. Session boundaries and transcript model calls pass through the same behaviour template as tool calls. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. Lifecycle boundaries use the same behaviour template as operation contexts.

### Operations with no event

Model internals and actions that do not trigger installed hooks cannot be inspected. Tool inputs are intent; they cannot prove every operation a shell command actually performs.

### Decisions that cannot be enforced and fallback behaviour

Allow continues; warn asks because Claude Code cannot show the warning without stopping. A blocked call is offered `ask` only when a human passing gate could satisfy every violated policy, `permission_mode` is `default`, and no applicable foreign `PermissionRequest` hook is detected (user, project, repository-root and main-checkout local settings, file-based managed settings and drop-ins, enabled/applicable plugin hooks and skill/subagent frontmatter); otherwise it is denied. What the human answers in Claude Code is not recorded as a Kyvvu gate: an execution after `ask` is recorded with its result and an `agent_native_unverified` annotation without a decision, so later `step_requires_gate` policies still block. Other blocks deny. Hook work (startup, recovery, request) shares one deadline of 80% of the installed hook timeout; expiry returns the `fail_mode` answer and names the applied mode. Closed mode denies; open mode shows a system message and defers to the agent's normal permission checks. Template mapping failures always deny the action, including in open or monitor mode. Post-action hooks cannot undo completed effects.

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
This harness integration reports `Tool input is unverifiable. Conflicting hooks: …`
with each handler's source path, plugin name and marketplace when applicable,
event, matcher and sanitized command (up to three handlers, then `+N more`).
Unreadable settings are named; task evidence retains the structured conflict list.
Remove or disable the named hook, narrow its matcher so it does not match this
tool, or run Kyvvu in monitor mode; then restart the Claude Code session.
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
