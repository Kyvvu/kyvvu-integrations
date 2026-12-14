# Hermes Agent

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

`kyvvu-hermes` adds Kyvvu to [Hermes Agent](https://github.com/NousResearch/hermes-agent),
the agent harness by Nous Research. Every tool call Hermes makes is evaluated
against Kyvvu policies before it runs, with the history of the session taken
into account, and recorded in a trace.

It is a harness integration. A Hermes plugin forwards Hermes' hooks to a
`kyvvu-serve` sidecar, and the sidecar returns allow, block, or ask the user.
Hermes' code is not changed and no fork is needed.

The `kind` field identifies the AAG action: `task.*` marks task boundaries, and
`step.*` describes an operation such as `step.exec` or `step.resource`.

## Install

```sh
uv tool install kyvvu-hermes
kyvvu-hermes setup --local
```

Requires Hermes Agent 0.18.2 or 0.19.x, Python 3.11+, and macOS or Linux.
Install `kyvvu-hermes` in an environment of its own, not in Hermes' Python
environment; `uv tool install` and `pipx install` do that.

`setup` copies the plugin to `<hermes home>/plugins/kyvvu`, adds `kyvvu` to
`plugins.enabled` in `<hermes home>/config.yaml`, and saves its configuration
in `~/.kyvvu/integrations/hermes/`. The Hermes home is `--hermes-home`, else
`HERMES_HOME`, else `~/.hermes`. Start a new Hermes session afterwards.

`--local` runs without an account on the packaged Hermes Safety manifest;
`--manifest` selects your own. For the platform, get an API key with
`kyvvu connect` and run:

```sh
kyvvu-hermes setup --api-key "$KV_API_KEY"
```

Setup registers the install as an agent and assigns no manifest. Assign
manifests to the agent on the platform. Until then its steps are recorded and
nothing is blocked. `kyvvu-hermes status` shows the state of the install.

## Example

```sh
uv run --no-sync --directory harnesses/kyvvu-hermes python examples/offline.py
```

The example loads the plugin the way Hermes does and calls its hooks with the
keyword arguments Hermes passes, against a local sidecar with the packaged
manifest. No Hermes install, model or account is needed. It prints:

```text
ALLOWED: ls -la
BLOCKED: rm -rf / (body did not run): [kyvvu] blocked by policy: No recursive delete of root
```

The commands are labels; the example's tool body only records that it ran.

## How it works

| Part | Where it runs | What it does |
| --- | --- | --- |
| Plugin `kyvvu` | Inside Hermes | Forwards hooks to the sidecar over a Unix socket that requires a per-install token, and returns the answer. Standard library only, no state. Starts the sidecar when the socket does not answer. |
| Sidecar | Its own process | `kyvvu-serve` from `kyvvu-engine` with the endpoint `POST /hermes/event`. Maps events with the behavior template, keeps each session's task, evaluates and records with the engine. Stops after `serve_idle_exit_seconds` without events. |

One Hermes session is one task. The task starts at `on_session_start`, or at
the first event of a session the sidecar has not seen (a resumed session, or a
sidecar that restarted), and ends at `on_session_finalize`.

A tool call passes two checks:

1. `pre_tool_call`: the call is mapped and evaluated. The plugin returns
   nothing (allow), a block directive, or an approve directive, which makes
   Hermes show its approval prompt.
2. `tool_execution` middleware, directly before the tool runs: the sidecar
   compares the arguments with the ones it evaluated. Changed arguments are
   evaluated again. A call that was blocked stays blocked here, also when
   another plugin's directive was honoured first at `pre_tool_call`.

`post_tool_call` adds the result to the recorded step.

## Decisions

The engine's decision is translated by the rule all harness integrations share
(`kyvvu_engine.harness_decision`):

| Engine decision | Answer to Hermes |
| --- | --- |
| allow | The tool runs. |
| warn | Approve directive: Hermes asks the user, with the warning as the reason. When nobody can be asked, the tool runs and the warning is logged. |
| block where every violated policy only requires a human gate | Approve directive with a rule key unique to the call. If Hermes then executes the call, the sidecar records a `step.gate` with `decision: pass` and `approves` set to the call, evaluates the call again, and lets it run only if that evaluation allows it. If Hermes does not execute it, a gate with `decision: deny` is recorded. |
| any other block | Block directive. The model receives the policy names as the tool result. |

With `enforce: false` (`setup --monitor`) every call runs and the decisions are
recorded only.

## The Hermes Safety manifest

`kyvvu_hermes/manifests/hermes-safety.yaml` is the example manifest used in
local mode. It blocks sending data out after a secret file was read, a few
irreversible commands, writes to credential stores and start-up files, and
changes that would switch Kyvvu off. It asks before `sudo`, force pushes, piping
a download into a shell, publishing a package and changing scheduled jobs, and
warns on tools the template has no rule for. Its terminal policies match the
command text with regular expressions, which shell indirection can evade.

## Uninstall

```sh
kyvvu-hermes uninstall
```

This stops the sidecar, removes the plugin directory and restores
`config.yaml`: byte for byte when the file was not changed since setup,
otherwise by taking `kyvvu` out of `plugins.enabled`. `--purge` also deletes
the saved configuration.

## What Kyvvu sees

Per tool call: the tool name, its arguments, the AAG kind and verb the template
gives it, and after execution its status, result and duration. Per model call:
model, provider, token counts and finish reason, without the messages. Per
session: start and end with platform and model.

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| pre_tool_call | `terminal_write_secret` → step.exec; `terminal_write` → step.exec; `terminal_secret` → step.exec; `terminal` → step.exec; `execute_code` → step.exec; `process` → step.exec; `browser_console` → step.exec; `browser_cdp` → step.exec; `read_file_secret` → step.resource GET; `read_file` → step.resource GET; `search_files_secret` → step.resource GET; `search_files` → step.resource GET; `write_file_secret` → step.resource POST; `write_file` → step.resource POST; `patch_secret` → step.resource PATCH; `patch` → step.resource PATCH; `web_search` → step.resource GET; `web_extract` → step.resource GET; `browser_navigate` → step.resource GET; `browser_read` → step.resource GET; `browser_write` → step.resource POST; `media_read` → step.resource GET; `media_generate` → step.resource POST; `send_message` → step.message POST; `clarify` → step.message POST; `delegate_task` → step.self POST; `cronjob` → step.self POST; `memory` → step.self PATCH; `skill_manage` → step.self PATCH; `todo` → step.self PATCH; `self_read` → step.self GET; `mcp_dynamic` → step.resource {{ mcp_verb }}; `unknown` → step.unknown | Captured |
| tool_execution | Ignored: Second check of the call evaluated at pre_tool_call; it has no meaning of its own. | Second check of a call already evaluated at pre_tool_call. It settles a pending approval and confirms the final arguments; changed arguments are evaluated again as a pre_tool_call context. |
| post_tool_call | Ignored: Completes the action evaluated at pre_tool_call with its result; it has no meaning of its own. | Completion of an evaluated call. Its result is added to that action; it creates no separate template context. |
| on_session_start | `session_start` → task.start | Captured |
| on_session_finalize | `session_finalize` → task.end | Captured |
| post_api_request | `model_call` → step.model | Captured |
| native_gate | `native_gate` → step.gate | Captured |
| input_denial | `input_denial` → step.unknown | Captured |
| transform_terminal_output | Ignored: Not subscribed. Kyvvu does not change tool output. | The plugin does not subscribe to this hook. |
| transform_tool_result | Ignored: Not subscribed. Kyvvu does not change tool results. | The plugin does not subscribe to this hook. |
| transform_llm_output | Ignored: Not subscribed. Kyvvu does not change model output. | The plugin does not subscribe to this hook. |
| pre_llm_call | Ignored: Not subscribed. User messages are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| post_llm_call | Ignored: Not subscribed. Final responses are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| pre_verify | Ignored: Not subscribed. It steers Hermes' verification loop and is not an agent action. | The plugin does not subscribe to this hook. |
| pre_api_request | Ignored: Not subscribed. Its return value is ignored, so the request cannot be stopped; the completed call is recorded from post_api_request. | The plugin does not subscribe to this hook. |
| api_request_error | Ignored: Not subscribed. Failed provider requests are not recorded in this release. | The plugin does not subscribe to this hook. |
| on_session_end | Ignored: Not subscribed. It fires after every turn; the task ends at on_session_finalize. | The plugin does not subscribe to this hook. |
| on_session_reset | Ignored: Not subscribed. on_session_finalize already closed the old session's task, and the new session opens its task on its first event. | The plugin does not subscribe to this hook. |
| subagent_start | Ignored: Not subscribed. The delegate_task call is checked as a tool call and the child session is its own task. | The plugin does not subscribe to this hook. |
| subagent_stop | Ignored: Not subscribed. The child session's own events describe its work. | The plugin does not subscribe to this hook. |
| pre_gateway_dispatch | Ignored: Not subscribed. Incoming gateway messages are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| pre_approval_request | Ignored: Not subscribed. Hermes does not fire it for the approval prompt of a plugin's approve directive on the CLI. | The plugin does not subscribe to this hook. |
| post_approval_response | Ignored: Not subscribed. Hermes does not fire it for the approval prompt of a plugin's approve directive on the CLI; the outcome is observed at tool_execution and post_tool_call. | The plugin does not subscribe to this hook. |
| kanban_task_claimed | Ignored: Not subscribed. Kanban board state is not an agent action; a worker's tool calls are checked in its own session. | The plugin does not subscribe to this hook. |
| kanban_task_completed | Ignored: Not subscribed. Kanban board state is not an agent action; the kanban_complete tool call is checked as a tool call. | The plugin does not subscribe to this hook. |
| kanban_task_blocked | Ignored: Not subscribed. Kanban board state is not an agent action; the kanban_block tool call is checked as a tool call. | The plugin does not subscribe to this hook. |
| tool_request | Ignored: Not subscribed. Kyvvu does not change tool arguments; pre_tool_call already receives the arguments this middleware produced. | The plugin does not subscribe to this hook. |
| llm_request | Ignored: Not subscribed. Kyvvu does not change provider requests. | The plugin does not subscribe to this hook. |
| llm_execution | Ignored: Not subscribed. A middleware that fails is skipped by Hermes, so it cannot refuse a model call reliably. | The plugin does not subscribe to this hook. |

Catalogue sources:
- [hermes-agent 0.19.0: VALID_HOOKS in hermes_cli/plugins.py and VALID_MIDDLEWARE in hermes_cli/middleware.py](https://pypi.org/project/hermes-agent/0.19.0/)
- [Hermes hooks documentation snapshot 2026-12-14](https://hermesagent.com/docs/user-guide/features/hooks)
- [Hermes middleware documentation snapshot 2026-12-14](https://hermesagent.com/docs/developer-guide/middleware)

<!-- END GENERATED COVERAGE -->

## Version support

`integration.yaml` declares `hermes-agent >=0.18.2,<0.20`; the tests run on
0.18.2 and 0.19.0. 0.18.2 is the first
release with the approve directive of `pre_tool_call`; the `tool_execution`
middleware exists since 0.17.0. The plugin reads four names of Hermes'
`tools.approval` module to learn whether a person can be asked
(`is_current_session_yolo_enabled`, `_YOLO_MODE_FROZEN`, `_is_interactive_cli`,
`_is_gateway_approval_context`). When the first two cannot be read, calls that
need approval are blocked.

## Known limitations

### AAG action kinds and verbs never emitted

`step.credential` and `task.idle` are never emitted. `DELETE` is emitted only
for MCP tools whose name contains `delete` or `remove`. `step.message` is
emitted for `send_message` and `clarify` only; user messages and final
responses are not recorded.

### Captured but ignored events and reasons

The plugin subscribes to `pre_tool_call`, `post_tool_call`, `post_api_request`,
`on_session_start`, `on_session_finalize` and the `tool_execution` middleware.
`post_tool_call` and `tool_execution` complete the action made at
`pre_tool_call` and have no meaning of their own. Every other hook of Hermes
0.19.0 is listed in the table above with the reason it is not used.

### Operations with no event

- Hermes loads no plugins with `--safe-mode`, and none from the user
  configuration with `--ignore-user-config`. Such sessions send no events.
- What a tool does inside its own process sends no event: commands inside a
  shell script, code inside `execute_code`, requests of a browser page, the
  work of an MCP server.
- Gateway messages, slash commands, context compression and skill loading send
  no event the plugin subscribes to.
- A session that ends without `on_session_finalize` (a killed process) leaves
  its task without a `task.end`.
- When the sidecar stopped during a session, the session's next event opens a
  new task with an empty history; policies over the task history start again.

### Decisions that cannot be enforced and fallback behavior

- Model calls are recorded after the provider answered and cannot be blocked.
- Warnings are shown as Hermes' approval prompt. When nobody can be asked the
  tool runs and the warning is written to Hermes' log and the sidecar's log.
- An approval counts as a human gate when Hermes executes a call for which
  Kyvvu returned an approve directive, in a session where Hermes would ask a
  person: not under `--yolo` or `/yolo`, not in a cron session, and with an
  interactive CLI or a gateway present. Otherwise the call is blocked without a
  prompt. On the CLI Hermes fires no hook that carries the user's answer, so
  the pass is inferred from the execution; the rule key is unique to the call,
  so Hermes' "session" and "always" answers approve nothing else.
- A `tool_execution` middleware of another plugin registered after Kyvvu's can
  change the arguments after Kyvvu's last check.
- Arguments above the engine's payload limit (262,144 bytes) are blocked before
  the tool runs.
- When the sidecar cannot be reached, `fail_mode` decides: `open` (the default)
  runs the tool, `closed` blocks it. When the sidecar is reached but returns no
  decision, the tool is blocked under `enforce` and runs in monitor mode.
  Template mapping failures always block.
- Hermes ignores a hook that raises, so the plugin catches every error itself
  and applies the rules above.
- `post_tool_call` runs after the tool; it cannot undo an effect.
