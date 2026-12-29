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

Requires Hermes Agent 1.0.7 up to and including 1.1, Python 3.11+, and macOS or Linux. Hermes
0.x is not supported; the `hermes-agent` package on PyPI is still 0.19.0, and
Hermes 1.x comes from its installer, Docker image or Nix. Install `kyvvu-hermes`
in an environment of its own, not in Hermes' Python environment; `uv tool install`
does that.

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

The [README](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-hermes/README.md) describes the settings.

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
| Plugin `kyvvu` | Inside Hermes | Forwards hooks to the sidecar over a Unix socket that requires a per-install token, and returns the answer. Standard library only, no state. Starts the sidecar when the socket does not answer, unless `external_sidecar` is set. |
| Sidecar | Its own process | `kyvvu-serve` from `kyvvu-engine` with the endpoint `POST /hermes/event`. Maps events with the behavior template, keeps each session's task, evaluates and records with the engine. |

One Hermes session is one task. The task starts at `on_session_start`, or at
the first event of a session the sidecar has not seen (a resumed session, or a
sidecar that restarted), and ends at `on_session_finalize`.

- A subagent works in the task of the session that started it, so policies see the
  steps of both. Its steps carry the property `subagent`. The task ends after the
  last subagent stopped.
- When Hermes compacts a conversation into a new session id, the task goes on.
- A task that is idle for `session_idle_seconds` expires. When its session
  continues, it gets a new task with an empty history.

A tool call is decided once, at `pre_tool_call`. Hermes fires this hook exactly
once per call, in its agent loop and for calls a script makes from `execute_code`,
and blocks the call when the hook fails or times out. The plugin returns nothing
(allow), a block directive, or an approve directive, which makes Hermes show its
approval prompt.

The `tool_execution` middleware holds a call to that decision when it runs after
`pre_tool_call`, which is the case for calls from `execute_code`. Arguments that
changed in between are evaluated again. In the agent loop Hermes runs the
middleware around `pre_tool_call`, which then already receives the final
arguments, so the middleware lets the call go on to the hook.

`post_approval_response` tells the sidecar what the person answered.
`post_tool_call` adds the result to the recorded step.

### Run the sidecar separately

The plugin starts the sidecar when it is needed. With `external_sidecar` it never
does, and you run the sidecar yourself, for example in a container next to the one
Hermes runs in:

```sh
export KYVVU_HERMES_CONFIG_DIR=/run/kyvvu     # a directory both sides can reach
kyvvu-hermes setup --external-sidecar --fail-mode closed --hermes-home /path/to/hermes-home
kyvvu-hermes serve --foreground
```

Set the same `KYVVU_HERMES_CONFIG_DIR` for Hermes, and give Hermes only two folders
in it. `plugin/` holds the plugin's settings and the access token, and can be
read-only. `run/` holds the socket. The API key and the policies stay outside both
folders. The files are readable by their owner only, so both sides run under the
same user id.

The agent can then no longer read or change its policies. Programs it runs can
still reach the socket, and the plugin itself is still in the Hermes home.

Our tests cover two separate processes on one machine. We have not tested a setup
with two containers.

### Model calls and the new plugin API of Hermes 1.1

The hooks that this plugin uses cannot stop a model call: Hermes ignores what
`pre_api_request` returns, and sends the request also when an `llm_request`
middleware of such a plugin fails.

The plugin therefore asks the engine to check a model call after it happened, from
`post_api_request`:

| Engine decision | What happens |
| --- | --- |
| allow | The call is recorded. |
| warn | The call is recorded, and the sidecar's log has the warning with the names of the policies. |
| block, or approval required | The engine records the call as `blocked`. The sidecar logs an error and records the call once more, with `.executed` after its action id, because it did run. The task ends as `task.error`. |

Hermes 1.1 has a second way to write a plugin, with
[`hermes_sdk`](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/developer-guide/plugins/sdk-guide.md),
which is in beta. A plugin of that kind can refuse a model call before it is sent, by
returning `BlockRequest` from its `llm_request` middleware. `kyvvu-hermes` does not
use `hermes_sdk`, for these reasons:

- A plugin is written for the hooks or for `hermes_sdk`. When it has both, Hermes loads
  the hooks and ignores the other part, so `hermes_sdk` cannot be used for model calls
  only.
- `hermes_sdk` does not tell a plugin whether a person can answer an approval. The
  plugin needs to know that, to block a call when nobody can approve it.
- Hermes 1.0 does not have `hermes_sdk`.

## Decisions

The engine's decision is translated by the rule all harness integrations share
(`kyvvu_engine.harness_decision`):

| Engine decision | Answer to Hermes |
| --- | --- |
| allow | The tool runs. |
| warn | Approve directive: Hermes asks the user, with the warning as the reason. "For this session" and "permanent" accept the violated policies for the rest of the task. The sidecar records the answer as a `step.gate`. When nobody can be asked, the tool runs, the warning is logged and there is no gate. |
| block where every violated policy only requires a human gate | Approve directive with a rule key unique to the call. When a person answers yes, the sidecar records a `step.gate` with `decision: pass` and `approves` set to the call, and evaluates the call again. The gate counts for this call only when the policy has `bind: action`, and else for the rest of the task. Any other outcome records `decision: deny`, and the tool does not run. |
| any other block | Block directive. The model receives the policy names as the tool result. |

The gate is the same for a warning and for a required approval:

```json
{
  "kind": "step.gate",
  "step_name": "approval",
  "properties": {
    "kind": "human",
    "approves": "<call_id of the tool call>",
    "scope": "once",
    "policies": ["Ask before sudo"]
  },
  "output": {"decision": "pass"}
}
```

- `scope` is `session` when the user accepted a warning "for this session" or
  "permanently". There is one gate for that answer, and none for the later calls that
  it covers.
- When the user refuses, `decision` is `deny`, and the refused call is recorded with
  `output.status: blocked`.
- When nobody answers a warning in time, Hermes does not run the tool. The trace then
  holds the refused call and no gate.
- An accepted warning is a passed human gate. It therefore also satisfies a
  `step_requires_gate` policy without `bind: action`.

With `enforce: false` (`setup --monitor`) every call runs and the decisions are
recorded only.

## The Hermes Safety manifest

`kyvvu_hermes/manifests/hermes-safety.yaml` is the example manifest used in
local mode. It blocks sending data out after a secret file was read, a few
irreversible commands, writes to credential stores and start-up files, and
changes that would switch Kyvvu off. It asks before `sudo`, force pushes, piping
a download into a shell, publishing a package, changing scheduled jobs and
installing plugins, skills or MCP servers, and warns on tools the template has no
rule for. Its terminal policies match the command text with regular expressions,
which shell indirection can evade.

### Files, and what can be read-only

`~/.kyvvu/integrations/hermes`, or the directory in `KYVVU_HERMES_CONFIG_DIR`, holds:

| Path | Content | Written by |
| --- | --- | --- |
| `config.json`, `install.json` | the configuration, and what `uninstall` restores | `setup` |
| `plugin/` | the plugin's settings and the access token | `setup` |
| `run/` | the socket, the lock, the process id and the log | the plugin and the sidecar |

If Hermes runs in a sandbox, you can make this directory read-only, with only `run/`
writable. A command that Hermes runs can then not change the settings of Kyvvu, such
as `fail_mode`. Run `setup` before the sandbox starts.

Two things stay outside this directory:

- The plugin itself is in the Hermes home, with the `config.yaml` that enables it. A
  command that can write there can remove Kyvvu from the next Hermes session.
- The sidecar runs under the same user as Hermes, so a command can try to stop it or
  to replace its socket.

## Uninstall

```sh
kyvvu-hermes uninstall
```

This stops the sidecar, removes the plugin directory and restores
`config.yaml`: byte for byte when the file was not changed since setup,
otherwise by taking `kyvvu` out of `plugins.enabled`. `--purge` also deletes
the saved configuration and the log.

## What Kyvvu sees

Per tool call: the tool name, its arguments, the AAG kind and verb the template
gives it, and after execution its status, result and duration. Per model call:
model, provider, token counts and finish reason, without the messages. Per
session: start and end with platform and model, and which steps a subagent made.

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| pre_tool_call | `terminal_write_secret` → step.exec; `terminal_write` → step.exec; `terminal_secret` → step.exec; `terminal` → step.exec; `execute_code` → step.exec; `process_manage` → step.exec; `browser_exec` → step.exec; `browser_cdp` → step.exec; `read_file_secret` → step.resource GET; `read_file` → step.resource GET; `search_files_secret` → step.resource GET; `search_files` → step.resource GET; `write_file_secret` → step.resource POST; `write_file` → step.resource POST; `patch_secret` → step.resource PATCH; `patch` → step.resource PATCH; `web_search` → step.resource GET; `web_extract` → step.resource GET; `x_search` → step.resource GET; `fetch_url` → step.resource GET; `browser_dialog` → step.resource POST; `drive_preview` → step.resource {{ action_verb }}; `browser_vault` → step.credential {{ action_verb }}; `computer_use` → step.resource {{ action_verb }}; `screen_read` → step.resource GET; `media_read` → step.resource GET; `media_generate` → step.resource POST; `agent_message` → step.message POST; `discord` → step.resource {{ action_verb }}; `clarify` → step.message POST; `react_to_message` → step.message POST; `delegate_task` → step.self POST; `cronjob_manage` → step.self POST; `extension` → step.self {{ action_verb }}; `memory` → step.self PATCH; `skill_manage` → step.self PATCH; `todo_list` → step.self PATCH; `tool_call` → step.self POST; `self_read` → step.self GET; `kanban` → step.self POST; `app_ui` → step.self PATCH; `mcp_dynamic` → step.resource {{ mcp_verb }}; `unknown` → step.unknown | Captured |
| tool_execution | Ignored: Holds a call to the decision made at pre_tool_call; it has no meaning of its own. | Compares a call that pre_tool_call already decided with that decision and its arguments; changed arguments are evaluated again as a pre_tool_call context. In the agent loop no decision exists yet and it does nothing. |
| post_tool_call | Ignored: Completes the action evaluated at pre_tool_call with its result; it has no meaning of its own. | Completion of an evaluated call. Its result is added to that action; it creates no separate template context. |
| post_approval_response | Ignored: Subscribed. The answer to a warning or a required approval of Kyvvu is recorded as native_gate. | The answer to a warning or a required approval of Kyvvu becomes the synthetic native_gate context. Answers to other requests are not forwarded. |
| on_session_start | `session_start` → task.start | Captured |
| on_session_finalize | `session_finalize` → task.end | Captured |
| post_api_request | `model_call` → step.model | Captured |
| subagent_start | Ignored: Subscribed. The child session works in its parent's task; the delegate_task call is checked as a tool call. | Links the child session to its parent's task; it creates no separate template context. |
| subagent_stop | Ignored: Subscribed. It ends the link to the parent's task; the child's own calls describe its work. | Ends the link of a child session to its parent's task; it creates no separate template context. |
| post_compaction | Ignored: Subscribed. When compaction moved the conversation to a new session id, the sidecar keeps the task; it has no meaning of its own. | Links the new session id to the task of the old one; it creates no separate template context. |
| native_gate | `native_gate` → step.gate | Captured |
| input_denial | `input_denial` → step.unknown | Captured |
| transform_terminal_output | Ignored: Not subscribed. Kyvvu does not change tool output. | The plugin does not subscribe to this hook. |
| transform_tool_result | Ignored: Not subscribed. Kyvvu does not change tool results. | The plugin does not subscribe to this hook. |
| transform_llm_output | Ignored: Not subscribed. Kyvvu does not change model output. | The plugin does not subscribe to this hook. |
| pre_llm_call | `message_in` → step.message GET | Captured |
| post_llm_call | `message_out` → step.message POST | Captured |
| pre_verify | Ignored: Not subscribed. It steers Hermes' verification loop and is not an agent action. | The plugin does not subscribe to this hook. |
| pre_api_request | Ignored: Not subscribed. Its return value is ignored, so the request cannot be stopped; the completed call is recorded from post_api_request. | The plugin does not subscribe to this hook. |
| api_request_error | Ignored: Not subscribed. Failed provider requests are not recorded in this release. | The plugin does not subscribe to this hook. |
| on_session_end | Ignored: Not subscribed. It fires after every turn; the task ends at on_session_finalize. | The plugin does not subscribe to this hook. |
| on_session_reset | Ignored: Not subscribed. on_session_finalize already closed the old session's task, and the new session opens its task on its first event. | The plugin does not subscribe to this hook. |
| pre_gateway_dispatch | Ignored: Not subscribed. Incoming gateway messages are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| pre_approval_request | Ignored: Not subscribed. The answer is taken from post_approval_response. | The plugin does not subscribe to this hook. |
| kanban_task_claimed | Ignored: Not subscribed. Kanban board state is not an agent action; a worker's tool calls are checked in its own session. | The plugin does not subscribe to this hook. |
| kanban_task_completed | Ignored: Not subscribed. Kanban board state is not an agent action; the kanban_complete tool call is checked as a tool call. | The plugin does not subscribe to this hook. |
| kanban_task_blocked | Ignored: Not subscribed. Kanban board state is not an agent action; the kanban_block tool call is checked as a tool call. | The plugin does not subscribe to this hook. |
| tool_request | Ignored: Not subscribed. Kyvvu does not change tool arguments; pre_tool_call already receives the arguments this middleware produced. | The plugin does not subscribe to this hook. |
| llm_request | Ignored: Not subscribed. Kyvvu does not change provider requests, and only a plugin written with hermes_sdk can refuse one here. | The plugin does not subscribe to this hook. |
| llm_execution | Ignored: Not subscribed. A middleware that fails is skipped by Hermes, so it cannot refuse a model call reliably. | The plugin does not subscribe to this hook. |
| agent_loop_stopped | Ignored: Not subscribed. It reports an interruption and is not an agent action. | The plugin does not subscribe to this hook. |
| gateway_platform_event | Ignored: Not subscribed. Incoming platform events are not agent actions. | The plugin does not subscribe to this hook. |
| on_human_input_request | Ignored: Not subscribed. The answer to a Kyvvu request is taken from post_approval_response. | The plugin does not subscribe to this hook. |
| on_human_input_resolved | Ignored: Not subscribed. It carries no answer; the answer to a Kyvvu request is taken from post_approval_response. | The plugin does not subscribe to this hook. |
| on_interim_message | Ignored: Not subscribed. Assistant text is not recorded as a step in this release. | The plugin does not subscribe to this hook. |
| on_kanban_dispatch_tick | Ignored: Not subscribed. Kanban board state is not an agent action. | The plugin does not subscribe to this hook. |
| on_kanban_task_updated | Ignored: Not subscribed. Kanban board state is not an agent action; the kanban tool call is checked as a tool call. | The plugin does not subscribe to this hook. |
| on_kanban_worker_exited | Ignored: Not subscribed. Kanban worker state is not an agent action. | The plugin does not subscribe to this hook. |
| on_kanban_worker_spawned | Ignored: Not subscribed. A worker's tool calls are checked in its own session. | The plugin does not subscribe to this hook. |
| on_kanban_worker_stale_claim | Ignored: Not subscribed. Kanban worker state is not an agent action. | The plugin does not subscribe to this hook. |
| on_room_member_activity | Ignored: Not subscribed. The agent's tool calls are checked in its own session. | The plugin does not subscribe to this hook. |
| on_session_delete | Ignored: Not subscribed. The task ended at on_session_finalize. | The plugin does not subscribe to this hook. |
| on_session_open | Ignored: Not subscribed. The task starts at on_session_start or at the first event of a resumed session. | The plugin does not subscribe to this hook. |
| on_session_prompt | Ignored: Not subscribed. The answer to a Kyvvu request is taken from post_approval_response. | The plugin does not subscribe to this hook. |
| on_session_prompt_settled | Ignored: Not subscribed. The answer to a Kyvvu request is taken from post_approval_response. | The plugin does not subscribe to this hook. |
| on_skill_lifecycle | Ignored: Not subscribed. It is bookkeeping; skill tool calls are checked as tool calls. | The plugin does not subscribe to this hook. |
| on_stream_start | Ignored: Not subscribed. The completed model call is recorded from post_api_request. | The plugin does not subscribe to this hook. |
| on_stream_delta | Ignored: Not subscribed. The completed model call is recorded from post_api_request. | The plugin does not subscribe to this hook. |
| on_stream_end | Ignored: Not subscribed. The completed model call is recorded from post_api_request. | The plugin does not subscribe to this hook. |
| on_tool_start | Ignored: Not subscribed. It cannot stop a call; the call was checked at pre_tool_call. | The plugin does not subscribe to this hook. |
| pre_auxiliary_call | Ignored: Not subscribed. Auxiliary model calls are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| post_auxiliary_call | Ignored: Not subscribed. Auxiliary model calls are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| post_curator_run | Ignored: Not subscribed. It reports maintenance and is not an agent action. | The plugin does not subscribe to this hook. |
| post_gateway_admission | Ignored: Not subscribed. Incoming messages are not recorded as steps in this release. | The plugin does not subscribe to this hook. |
| pre_background_review | Ignored: Not subscribed. The review's tool calls are checked as tool calls. | The plugin does not subscribe to this hook. |
| pre_command | Ignored: Not subscribed. Slash commands come from the user and are not agent actions. | The plugin does not subscribe to this hook. |
| pre_transcription | Ignored: Not subscribed. Transcription of incoming audio is not an agent action. | The plugin does not subscribe to this hook. |
| transform_api_error_classification | Ignored: Not subscribed. Kyvvu does not change error handling. | The plugin does not subscribe to this hook. |
| on_steer_drained | `message_in_turn` → step.message GET | Captured |
| llm_http_response | Ignored: Not subscribed. The completed model call is recorded from post_api_request. | The plugin does not subscribe to this hook. |

Catalogue sources:
- [hermes-agent v1.1.2: VALID_HOOKS in hermes_cli/plugins.py and VALID_MIDDLEWARE in hermes_cli/middleware.py](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/hermes_cli/plugins.py)
- [Hermes hooks documentation at v1.1.2](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/user-guide/features/hooks.md)
- [Hermes middleware documentation at v1.1.2](https://github.com/NousResearch/hermes-agent/blob/v1.1.2/apps/docs/content/en/developer-guide/middleware.md)

<!-- END GENERATED COVERAGE -->

## Version support

`integration.yaml` declares `hermes-agent >=1.0.7,<1.2`. The tests run on 1.1.2 and
1.0.8 in CI. Hermes 1.x runs its hooks and its
middleware in another order than 0.x, so 0.x is not supported.

The plugin asks Hermes whether a person can be reached for an approval, through
`approval.gate` (`is_approval_bypass_active`, `_yolo_active`, `_presence`) and
`agent.turn_facade.detached_fork_origin`. When one of these cannot be read, calls
that need approval are blocked.

## Known limitations

### AAG action kinds and verbs never emitted

`task.idle` is emitted by the engine only, for a task that expired or was open
when the sidecar stopped. `DELETE` is emitted for MCP and connector tools whose
name contains `delete` or `remove`, and for the actions `remove` and
`delete_message` of Hermes' own tools. `step.message` is emitted for the messages of
the user, the final answer of each turn, questions to the user, reactions and
messages to remote agents.

### Captured but ignored events and reasons

The plugin subscribes to `pre_tool_call`, `post_tool_call`,
`post_approval_response`, `post_api_request`, `pre_llm_call`, `post_llm_call`,
`on_steer_drained` (Hermes 1.1 and newer), `on_session_start`,
`on_session_finalize`, `subagent_start`, `subagent_stop`, `post_compaction` and
the `tool_execution` middleware. Every other hook of Hermes 1.1.2 is listed in the
table above with the reason it is not used.

### Operations with no event

- Hermes loads no plugins with `--safe-mode`, and none from the user
  configuration with `--ignore-user-config`. Such sessions send no events.
- What a tool does inside its own process sends no event: commands inside a
  shell script, network traffic of a program, requests of a browser page, the
  work of an MCP server. Python run by `execute_code` and `browser_exec` is seen as
  one call; the Hermes tools that an `execute_code` script calls are checked
  one by one.
- Slash commands, context compression and auxiliary model calls (titles, summaries,
  vision) are not recorded. A message is recorded when it starts a turn, so a message
  that Hermes itself refuses or drops is not in the trace.
- A message that the user types while the agent is working changes the running turn
  ("Redirected current turn"). Hermes has no event for that message, so it is not
  recorded. What the agent does with it is checked and recorded as usual. A message
  sent with `/steer` is recorded on Hermes 1.1 and newer.
- The answer of a turn that was interrupted or failed is not recorded. An image or
  another attachment of a message is recorded as its type.
- The task that a subagent gets and its answer are not recorded as messages of the
  user: they are the input and the result of the `delegate_task` call.
- When the sidecar was restarted during a session, the session's next event opens
  a new task with an empty history; policies over the task history start again.

### Decisions that cannot be enforced and fallback behavior

- Model calls are checked after the provider answered, so a policy cannot stop one; see
  [Model calls and the new plugin API of Hermes 1.1](#model-calls-and-the-new-plugin-api-of-hermes-11).
- Messages of the user and final answers are recorded, and no policy is checked on them.
- Warnings are shown as Hermes' approval prompt. When nobody can be asked, the
  tool runs and the warning is written to the sidecar's log.
- A gate passes only when a person answers Hermes' prompt. Under `--yolo` or
  `/yolo`, with `approvals.mode: off`, in cron, webhook and API sessions without an
  approver and in single queries (`hermes chat -q`), the call is blocked without a
  prompt. An answer passes the gate of one call, also "for this session" and
  "permanent": the rule key is unique to the call. After a warning these two answers
  accept the violated policies until the task ends, and Kyvvu keeps nothing after
  that.
- Under `plugins.isolation: host` Hermes runs plugins in another process, where the
  approval state cannot be read. Calls that need a gate are blocked, and warnings
  are still put to Hermes.
- Hermes applies a `modify` directive of another plugin after all `pre_tool_call`
  hooks answered. In the agent loop no later hook can stop the call. The trace holds
  the arguments that ran and the sidecar log warns.
- In the agent loop no hook runs between the user's approval and the tool. When a
  policy starts to block the call while the user is deciding, the approved call
  still runs. The trace shows it and the task ends as `task.error`.
- Arguments above the engine's payload limit (262,144 bytes) are blocked before
  the tool runs.
- When the sidecar cannot be reached, `fail_mode` decides: `open` (the default)
  runs the tool, `closed` blocks it. A call that ran this way is recorded when the
  sidecar answers again before the call completes. When the sidecar is reached but
  returns no decision, the tool is blocked under `enforce` and runs in monitor
  mode. Template mapping failures always block.
- Hermes blocks a call when the plugin takes longer than
  `plugins.hook_callback_timeout` (30 seconds by default).
- `post_tool_call` runs after the tool; it cannot undo an effect.
