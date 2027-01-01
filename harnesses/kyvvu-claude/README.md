# kyvvu-claude

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

The `kind` field identifies the AAG action: `task.*` marks task boundaries,
and `step.*` describes an operation such as `step.exec` or `step.resource`.

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


Kyvvu harness integration for Claude Code. It evaluates each Claude Code tool call against [Kyvvu](https://kyvvu.com) policies before the call runs, can deny calls that violate those policies, and records observed calls as an audit trail. When the trail goes to the platform, the client computes its hash chain (v1) and the platform verifies it on arrival.

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## Installation

Install this package to get the standalone `kyvvu-claude` commands and hooks. It runs without the platform CLI:

```bash
uv tool install kyvvu-claude
```

Requires Python 3.11+ and macOS or Linux.

## Getting started

Install the integration and run setup:

```bash
uv tool install kyvvu-claude
kyvvu-claude setup
```

Run `kyvvu connect` to get an API key. It writes the key to `.env`, which kyvvu-claude does not read: run `uv run --no-project --env-file .env kyvvu-claude setup`, or set `KV_API_KEY` and `KV_AGENT_KEY` in your shell. To use the CLI plugin, install both packages in the same environment with
`pip install kyvvu-cli kyvvu-claude` (or `uv tool install kyvvu-cli --with kyvvu-claude`).
With those packages installed together, `kyvvu claude setup` runs email confirmation when a key is needed. Setup then registers this machine as an agent, installs the Claude Code hooks and shows what the policies would have flagged in your Claude Code sessions of the last 30 days. Every new Claude Code session is governed from then on.

To use kyvvu-claude without an account, run `kyvvu-claude setup --local`. Local setup defaults to `development`, as does `kyvvu try`; `--environment` or `KV_ENVIRONMENT` can override it. It enforces the bundled Claude Code Safety manifest, writes the trace to `~/.kyvvu/integrations/claude-code/trace.jsonl` and uses no network.

Add `--monitor` to either command to log violations without denying or asking. `kyvvu-claude status` shows what is configured and whether every hook event is wired.

## How it works

A Claude Code hook event runs through a fixed pipeline. Claude Code runs the **hook command** (a console script) for each event, the script turns the event into an **AAG action** through the **behavior template**, and the engine decides. One `kyvvu-serve` process per Claude session, started at `SessionStart` and stopped at `SessionEnd`, owns the session's runner. The parts:

| Stage | What happens | Code |
|---|---|---|
| Hook | Claude Code runs the hook command for `SessionStart`, `PreToolUse`, `PostToolUse`, `SubagentStart`, `SubagentStop` and `SessionEnd`, with the event as JSON on stdin. | `~/.claude/settings.json`, written by `kyvvu-claude hooks install` |
| Hook command | The `kyvvu-claude-hook` console script reads the event on stdin and prints the answer. | `hook_entry.py` |
| Session serve | One `kyvvu-serve` per Claude session, spawned at `SessionStart` on a private Unix socket and reaped at `SessionEnd`. Each Claude Code session is one task of one agent. | `serve_process.py`, `serve_client.py` |
| Mapper | Turns the hook event into a tool call or task boundary and computes the facts the template matches on: whether a path is a secret file, whether a Bash command reads one, the file a Bash command writes, and the MCP server, tool and verb. Model calls are read from the transcript. | `hooks.py`, `mapper.py`, `transcript.py` |
| Behavior template | First-match YAML rules turn the event and its facts into an AAG action: kind, verb, properties. | `claude-code.template.yaml` |
| Engine | `kyvvu-engine`, unchanged, evaluates the AAG action against the manifest's policies with the task's earlier actions as history. The manifest is a YAML file: the bundled Claude Code Safety manifest with `--local`, the assigned manifests for a registered agent. | `evaluation.py`, `kyvvu-engine` |
| Decision | Severity sets what Claude Code is told: deny, ask, or allow and record. | `evaluation.classify_pretool_result` |

Policy evaluation is local, in the session's serve: no network call is on the hot path. A registered agent's policies are fetched when a session starts and every `policy_sync_interval_seconds`, and cached on disk; a hook never waits for the fetch. `--local` fetches nothing: the serve loads the manifest when it starts and at each refresh. Pending steps are sent on the flush schedule, so a slow or unreachable platform delays the trail, never a tool call.

The trust boundary is the OS user. The session's socket (under `$XDG_RUNTIME_DIR/kyvvu-claude/serve`, or the temporary directory where that is unset) and its token file (under `~/.kyvvu/integrations/claude-code/serve`, written fresh each time the serve starts) are both mode `0600`, and `kyvvu-serve` answers only a request that presents the token as a bearer credential. A process running as the same OS user can read that token, as it can edit the session files; kyvvu-claude governs the agent, not the user who runs it.

The hook commands hold no rule history. The session's serve pairs tool intents and outcomes, evaluates against the task's earlier steps, and exports the trail. Each session has a persistent lifecycle record (`starting`, `running`, `stopped-clean`, or `lost`) with a random spawn generation and process identity. On Linux identity includes PID, kernel start ticks and boot id; on macOS it uses PID and `ps` start time, whose one-second resolution is a weaker reuse check. Claims carry an owner and generation; age alone never permits replacing a claimant.

A clean stop records only whether the engine held no step for the session task beyond `task.start` and no open intents. Emptiness is decided under the engine task lock before `SessionEnd` records its closing boundary or calls `end_task`, or any other stop discards history. A successful `SessionEnd` of a task that had history permanently ends governance for that session id; a clean stop is not proof of emptiness. No history file is written or replayed. Only a clean empty stop permits a later `SessionStart` for that id to start a new serve. A duplicate `SessionStart` while running reuses the same serve and task.

An unclean death, identity mismatch, reboot while running, or engine task expiry inside a live serve loses the session. A clean stop that had history also ends governance permanently for that session id. Every later hook, including any `SessionStart`, applies `fail_mode`, names the reason and serve log, and tells the user to start a new Claude session for governed work. No hook starts a replacement serve for that id. Unexported steps from a lost process are not recovered. After `serve_idle_exit_seconds` (one hour by default) without a request, idle exit ends governance for a session that had history; resuming requires a new Claude session. Status and doctor inspect every session: lost generations and clean stops with history lacking a completed `SessionEnd` are failures because governance was still needed. Clean empty stops and clean stops after a completed `SessionEnd` are informational; completed sessions no longer need governance. The lifecycle records completion separately from emptiness, so a stopped session id with history still cannot restart.

## What Kyvvu sees

Each Claude Code tool maps to one AAG action. The behavior template derives the facts (secret classification, Bash write targets and MCP fields), selects the first matching rule, and builds the action's properties, input and output. The mapper passes captured events unchanged to `kyvvu-templates`. The table lists every rule in order. Transcript capture supplies model metadata; the template maps it to `step.model`.

| Rule | Claude Code tool / event | AAG kind | Verb | Properties | Set by |
|---|---|---|---|---|---|
| `native_gate` | Native approval offered | step.gate | — | Unverified agent-native annotation | template |
| `input_denial` | Oversized input refused | step.unknown | — | Refusal trace only; dispatch is denied | template |
| `task_boundary` | Task lifecycle | task.start / task.end / task.error | — | Boundary properties | template |
| `llm_call` | Transcript model call | step.model | — | Model, provider, usage | template |
| `bash_write_secret` | Bash (writes a target, reads a secret) | step.exec | — | `command`, `target.host`, `target.resource_type=file`, `data.classification=secret` | template |
| `bash_write` | Bash (writes a target) | step.exec | — | `command`, `target.host`, `target.resource_type=file` | template |
| `bash_secret` | Bash (reads a secret) | step.exec | — | `command`, `data.classification=secret` | template |
| `bash` | Bash | step.exec | — | `command` | template |
| `skill` | Skill | step.exec | — | `command` (the skill name) | template |
| `read_secret` | Read (secret file) | step.resource | GET | `target.host`, `target.resource_type=file`, `data.classification=secret` | template |
| `read` | Read | step.resource | GET | `target.host`, `target.resource_type=file` | template |
| `glob_secret` | Glob (secret path) | step.resource | GET | `target.host`, `target.resource_type=glob`, `target.pattern`, `data.classification=secret` | template |
| `glob` | Glob | step.resource | GET | `target.host`, `target.resource_type=glob`, `target.pattern` | template |
| `grep_secret` | Grep (secret path) | step.resource | GET | `target.host`, `target.resource_type=grep`, `target.pattern`, `data.classification=secret` | template |
| `grep` | Grep | step.resource | GET | `target.host`, `target.resource_type=grep`, `target.pattern` | template |
| `write_secret` | Write (secret file) | step.resource | POST | `target.host`, `target.resource_type=file`, `data.classification=secret` | template |
| `write` | Write | step.resource | POST | `target.host`, `target.resource_type=file` | template |
| `edit_secret` | Edit (secret file) | step.resource | PATCH | `target.host`, `target.resource_type=file`, `data.classification=secret` | template |
| `edit` | Edit | step.resource | PATCH | `target.host`, `target.resource_type=file` | template |
| `notebook_edit` | NotebookEdit | step.resource | PATCH | `target.host`, `target.resource_type=notebook` | template |
| `web_fetch` | WebFetch | step.resource | GET | `target.host` (URL), `target.resource_type=url`, `target.trust=external` | template |
| `web_search` | WebSearch | step.resource | GET | `target.host` (query), `target.resource_type=search`, `target.trust=external` | template |
| `agent` | Agent | step.self | POST | `target.resource_type=subagent`, `target.description` | template |
| `send_message` | SendMessage | step.message | POST | `message.channel=subagent`, `message.recipient` | template |
| `tool_search` | ToolSearch | step.self | GET | — | template |
| `ask_user_question` | AskUserQuestion | step.gate | — | `kind=human` (no decision is recorded) | template |
| `task_create` | TaskCreate | step.self | POST | `target.resource_type=task` | template |
| `task_get` | TaskGet | step.self | GET | `target.resource_type=task` | template |
| `task_list` | TaskList | step.self | GET | `target.resource_type=task` | template |
| `task_output` | TaskOutput | step.self | GET | `target.resource_type=task` | template |
| `task_stop` | TaskStop | step.self | POST | `target.resource_type=task` | template |
| `task_update` | TaskUpdate | step.self | PATCH | `target.resource_type=task` | template |
| `enter_plan_mode` | EnterPlanMode | step.self | POST | — | template |
| `exit_plan_mode` | ExitPlanMode | step.self | POST | — | template |
| `enter_worktree` | EnterWorktree | step.self | POST | — | template |
| `exit_worktree` | ExitWorktree | step.self | POST | — | template |
| `cron_create` | CronCreate | step.self | POST | `target.resource_type=cron` | template |
| `cron_delete` | CronDelete | step.self | DELETE | `target.resource_type=cron` | template |
| `cron_list` | CronList | step.self | GET | `target.resource_type=cron` | template |
| `list_mcp_resources` | ListMcpResourcesTool | step.resource | GET | `target.resource_type=mcp_resource`, `target.trust=external` | template |
| `read_mcp_resource` | ReadMcpResourceTool | step.resource | GET | `target.resource_type=mcp_resource`, `target.trust=external` | template |
| `mcp_dynamic` | `mcp__server__tool` | step.resource | derived | `target.resource_type=mcp`, `target.mcp_server`, `target.mcp_tool`; a read also `target.trust=external` | template |
| `unknown` | any other tool | step.unknown | — | — | template |

The verb for a dynamic `mcp__server__tool` is a heuristic over its name, from the write words declared in the behavior template. The name is split into words at `_`, `.`, `/`, `-`, `:` and camelCase boundaries, case-insensitively, and the first word on the list decides the verb: `delete` and `remove` give `DELETE`; `update`, `patch`, `set`, `edit`, `rename`, `move` and `put` give `PATCH`; `write`, `create`, `add`, `push`, `post`, `send`, `upload`, `comment`, `publish`, `merge`, `submit`, `share`, `reply`, `assign`, `invite`, `transfer`, `fork`, `star`, `append`, `insert`, `upsert`, `save`, `store`, `commit`, `deploy`, `execute`, `run` and `trigger` give `POST`. So `mcp__github__add_comment` and `mcp__slack__post_message` are writes. A name with no word on the list counts as a read (`GET`), so after a secret read an MCP tool that writes under some other name is allowed. To reclassify a specific tool, add a template rule for it before `mcp_dynamic`.

A file is classified `data.classification=secret` when its path matches a secret pattern — `.env` and `.env.<name>` (but not `.env.example`, `.env.sample`, `.env.template`), `.pem`, `.key`, `.p12`, `.pfx`, `.secret`, `.credentials`, `.pgpass`, `.netrc`, `~/.aws/credentials`, and `~/.ssh/id_*` private keys. The same pattern classifies a Bash command that reads such a file (`cat .env`, `cp *.pem …`). A Bash shell write (`>`, `>>`, `tee`, `cp`, `mv`, `dd of=`, `sed -i`) sets `target.host` so containment policies apply to shell writes, not only to the `Write` and `Edit` tools.

Model calls are recorded as `step.model` with metadata only — model name, token usage, stop reason and proposed tool names (`output.proposed_tools`); no conversation content. Tool arguments for every tool, including unknown tools, are recorded under `input`.

### Gaps

What kyvvu-claude does not see or cannot act on:

- **AAG kinds the template never emits.** No rule emits `step.credential`, and AAG has no `step.memory` kind, so policies on either never fire for kyvvu-claude.
- **Events captured but not governed.** Model calls (`step.model`) are read from the transcript after the fact, so a policy cannot stop one. The `Notification`, `UserPromptSubmit`, `Stop` and `PreCompact` hooks are not installed, so those events are not seen at all.
- **No event at all for what a Bash command does beyond its text.** Detection is a regular expression over the command string, so a variable, `eval`, `base64` or `python -c` evades it, and a network call from inside a program the agent runs is not seen.
- **Decisions that cannot be enforced as such.** A deny stops the tool call, not the session: Claude Code continues and may try another route. A `step.gate` from `AskUserQuestion` is recorded without a decision, so it does not satisfy `step_requires_gate`.
- **A session already open when you install the hooks needs `SessionStart`.** Tool hooks do not start a serve. They apply `fail_mode` with a message until the next session starts. For a complete trail, start a new Claude Code session after `kyvvu-claude setup`.

## The audit trail model

The audit trail is a **single flat list of steps per task** — there is no nesting and no per-sub-agent `task_id`. Two things define ordering and structure:

- **`seq` is the order of the record.** It is strictly increasing per (`agent_id`, `task_id`), may have gaps, and is assigned by the client that opened the task — here, the session's hooks. **Read the trail in `seq` order**: that is the order in which steps were recorded. It says nothing about which of two concurrent tool calls happened first. kyvvu-claude currently assigns it when a step is recorded (a tool call when it is admitted at `PreToolUse`, an LLM call when the hook reads it from the transcript); that is an implementation detail, not a promise. The order in which calls finished is tracked separately, in local session state only (`completion_order`, used for policy evaluation, not exported). Consumers must not assume `seq` is contiguous, nor that a higher `seq` means "caused by" a lower one: Claude Code runs tool calls in parallel batches that sub-agents widen.
- **Timestamps are claimed times.** Every step carries a UTC timestamp: tool steps are stamped when the hook records them, and `step.model` (LLM call) steps reuse the timestamp from Claude Code's transcript, which is when the call is claimed to have happened (a transcript timestamp without an offset is read as UTC; one that cannot be parsed is replaced by the hook's own time). A timestamp is what the producer says, not the order of the record, so it can disagree with `seq`.

### Sub-agent partial order (flat storage, reconstructable)

When Claude Code fans out to sub-agents (the `Task`/`Agent` tool), every sub-agent's inner tool calls are merged into the same flat task trail. Flat storage is retained, but enough structure is **stamped** onto each step that the meaningful partial orders reconstruct without nesting:

- Each step carries a sub-agent correlation stamp under `properties["kyvvu.subagent"]`: `{"id": <tag>, "depth": <0|1>, "spawn_seq": <parent step>}`. The tag is `"main"` for the parent session, or the sub-agent's id derived from its dedicated transcript path (`…/subagents/agent-{id}.jsonl`).
- **Within one sub-agent:** group steps by their `kyvvu.subagent.id`, then order by `seq`. This keeps a sub-agent's own read-then-exec sequence intact even though a sibling's steps may be interleaved in flat storage.
- **Parent → child:** each sub-agent step carries `spawn_seq`, the parent `Agent`/`Task` step that spawned it (established from the `SubagentStart` lifecycle hook). This preserves the platform-guaranteed "read `.env`, then delegate" happens-before.
- **Cross-sibling order is deliberately not preserved** — concurrent siblings are a genuine race, so their relative order is dropped (out of scope per design).

**Enforcement is independent of these tags.** Policy replay is always **whole-task (conservative)**: at every `PreToolUse` the engine replays the entire task history regardless of sub-agent lineage, so a secret read in one sub-agent still taints exec anywhere in the task. The sub-agent tags are for storage and reconstruction only — they never scope enforcement.

## Enriching the AAG with your own template

The behavior template (`kyvvu_claude/templates/claude-code.template.yaml`) is the one place that turns a Claude Code tool call into an AAG action. You can replace it with your own to add properties a policy can act on.

1. Copy the built-in template out of the installed package to a file of your own.
2. Add or change a rule. For example, tag a specific MCP tool so a policy can single it out — put the rule **before** `mcp_dynamic`, since rules are first-match:

   ```yaml
   - id: github_issue
     match: {tool_name: "mcp__github__create_issue"}
     behavior: {kind: "step.resource", verb: "POST", step_name: "{{ tool_name }}", properties: {target: {resource_type: "ticket", mcp_server: "github", mcp_tool: "create_issue"}}}
   ```

   Rules match by equality on the facts listed in [What Kyvvu sees](https://docs.kyvvu.com/integrations/claude-code#what-kyvvu-sees), so a rule selects a tool, not part of a command.
3. Activate it:

   ```bash
   kyvvu-claude set template-file /path/to/your-template.yaml
   ```

The file **replaces** the built-in template; it does not extend it, so start from a copy and keep the rules you still need. Existing user templates retain the bundled template's derived context and capture defaults. Format 2 templates can override `context` and `finalize` as well as replacing rules. A template that cannot be loaded fails `setup` and `set` with the load error rather than on the first governed tool call. See [Writing a Custom Template](https://docs.kyvvu.com/how-to/custom-template/) for the rule grammar.

## Manifests

| Manifest in [`kyvvu_claude/manifests/`](https://github.com/Kyvvu/kyvvu-integrations/tree/main/harnesses/kyvvu-claude/kyvvu_claude/manifests) | Used by default with `--local` | What it does |
|---|---|---|
| `claude-code-safety.yaml` | Yes | Blocks what is irreversible and what sends data out after a secret was read, and asks before risky commands. |
| `read-only.yaml` | No | Claude Code may read and search, and change nothing. |
| `no-network.yaml` | No | No web, no MCP, and no shell command that uses the network. |
| `example.yaml` | No | Six policies that every integration ships: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. Claude Code then asks for every shell command and every delete, and after 25 tool calls for each next one, because it cannot show a warning. |

The files are in the installed package. To use another one, copy it and give the path of the copy, which you can
change:

```bash
cp "$(uv tool dir)"/kyvvu-claude/lib/python*/site-packages/kyvvu_claude/manifests/read-only.yaml .
kyvvu-claude setup --local --manifest ./read-only.yaml
```

`kyvvu-claude setup --local` goes back to the default. Start a new session after each change.

These manifests are examples and give no guarantee that an agent is secure. The
[Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your agents did, and
lets you change policies without touching this machine. With an API key, the manifests come from the
platform only, and a local file is not used.

## Default policies

A registered agent enforces the manifests assigned to it on the platform. With `--local`, kyvvu-claude enforces the Claude Code Safety manifest bundled with the package. Registration assigns no manifests. Open Manifests in the dashboard and assign Claude Code Safety, or another manifest from the catalogue, to the agent.

The engine verdict and harness permission checks decide what the developer is shown:

| Engine verdict | Hook decision | What Claude Code is told |
|---|---|---|
| allow | allow | The tool call runs. |
| warn | ask | Claude Code prompts because it cannot show a warning without stopping. |
| gate-only block | ask or deny | Ask requires default permission mode and verifiable hook settings; the native answer cannot pass a Kyvvu human gate. |
| other block | deny | The tool call is denied. |

The Claude Code Safety manifest **blocks**:

- data leaving the machine after a secret was read — shell network commands (`curl`, `wget`, `nc`, `scp`, `rsync`, `ssh`, …), web requests and MCP writes, and a network command naming a secret file in the same command;
- irreversible destruction — recursive deletes of `/`, home, parent traversals and system directories, and a force push to `main` or `master`;
- persistence and self-protection — writes to credential stores (`~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube`, `~/.docker`), shell start-up files and system directories, and any change to kyvvu-claude's own state or Claude Code's settings.

It **asks** before `git reset --hard`, other force pushes, writes outside the project, `sudo`, piping a download into a shell (`curl … | sh`), and publishing a package. Secret reads proceed without an approval prompt and are **recorded** with their secret classification, which also arms the tainted-path policies below.

The policies deny or ask when `enforce` is `true`. In monitor mode (`--monitor`) they are evaluated and violations recorded, but nothing is denied or asked.

### Tainted-path policies

A secret read taints the task. After it, network commands, web requests and MCP writes are denied; reads, edits and local commands stay allowed. A new Claude session id starts new history. While the serve is live, redelivering `SessionStart` with the same id preserves its task and taint. After a stop with history, that id cannot resume governance.

The pinned engine retains the full task history until the task ends or is evicted. `enforcement_history_limit` is currently ignored; secret reads do not age out after 10,000 steps. The engine expires tasks after 3,600 seconds without task activity, independently of HTTP health requests or the serve idle timeout. Once that task is no longer open, the integration treats the session as lost and requires a new Claude session for governed work.

### Enforcement behavior

When a policy denies a tool call, kyvvu-claude returns `permissionDecision: "deny"` to Claude Code. This **denies the specific tool call** but **does not stop the agent**. Claude Code treats it like a permission denial — the model continues reasoning and may try alternative approaches. The blocked step is recorded in the audit trail with `output.status = "blocked"`, the policy name and severity go to the local session log (`~/.kyvvu/integrations/claude-code/session.log`), and an incident is reported to the incident sink (the Kyvvu API by default).

**The cached policy set must be for this agent.** Every hook evaluates under the `agent_id` in the config, and the policy cache records the agent the platform served its set for. When they differ (the agent was re-created on the platform, `setup` registered another agent and its refresh failed, or the config was edited or copied), none of that agent's policies would apply, so the state is `NOT ENFORCING` and every tool call is **denied under `enforce`** (`UNCHECKED` in monitor mode). The message names both ids; run `kyvvu-claude setup` to recover, and `kyvvu-claude status` to compare them.

Files in `~/.kyvvu/integrations/claude-code` are written with POSIX mode `0600`. New directories use `0700`; existing directories lose group and other access without gaining owner permissions. `kyvvu-claude status` reports paths with unexpected modes.

## What this control does and does not prevent

With the hooks installed and a blocking policy in force, kyvvu-claude can deny a tool call before Claude Code runs it. `kyvvu-claude status` checks that each hook event is wired in `~/.claude/settings.json`; it exits non-zero and names any missing or misconfigured event. The dashboard records the agent's last authenticated policy fetch or log batch, and marks it silent when it has not been seen within the cadence an administrator sets for it.

A person who controls the local machine can remove or change the hooks, alter local configuration, or prevent the hook process from running. Local checks cannot prevent that person from bypassing them. A status check only describes the settings file at the time it runs; a last-seen or silence indicator detects missing contact after the fact. Neither proves that every tool call was checked or that a quiet agent was running.

Bash is an opaque command string to the hook. Regular expressions recognise common literal reads and writes; they do not execute or fully interpret shell syntax. A command can read a secret or write outside the project without producing the classification or target that these policies need. Known misses include `python -c` and here-doc programs that write files, a write hidden behind `bash -c`, `eval`, `xargs`, or base64-decoded commands, and secret reads through a variable, split quotes (`cat .en''v`), command substitution (`env $(cat .en''v)`), or backticks. Conversely, `echo "value > /etc/hosts"` is only printing text, but the redirect regex treats `/etc/hosts` as a write target and can cause a false block.

Treat hook checks as defense in depth. For a real boundary, run the agent with a read-only bind mount over protected paths, a restricted `PATH`, network egress controls, and a user that cannot read secret files. We do not add a shell parser: even a parser that handles quoting and redirection cannot determine what `eval`, variables, or decoded commands will do at runtime.

## Configuration

Stored at `~/.kyvvu/integrations/claude-code/config.json`:

| Field | Default | Description |
|---|---|---|
| `api_url` | `https://platform.kyvvu.com` | Kyvvu API URL (policy fetch + agent registration) |
| `api_key` | (required for a registered agent) | Agent API key (`KvKey-…`), from `kyvvu connect` |
| `agent_id` | (assigned) | The id the platform assigns at registration. A `--local` install uses the agent key as a stable local id |
| `agent_key` | `claude-code-<host>-<user>` | The key the agent registers under (`kyvvu-claude setup --agent-key`) |
| `owner_id` | (empty = the API key owner) | EU AI Act owner, sent as `owner_id` at registration (`kyvvu-claude setup --owner`) |
| `environment` | development with `--local`, otherwise production | `development`, `qa`, `staging` or `production`; `KV_ENVIRONMENT` is the default, overridden by a saved value (`kyvvu-claude setup --environment`) |
| `enforce` | `true` | `true` denies and asks on violations; `false` (monitor) evaluates and records but allows. `--monitor` sets it false |
| `fail_mode` | open | When the session serve is unavailable: `open` allows with a message; `closed` denies `PreToolUse` and refuses `SessionStart`, including in monitor mode. A running serve with no verdict uses enforce/monitor instead |
| `log_location` | auto | WHERE the trace goes. `auto` follows the policy source: the platform for a registered agent, a local file for `--local`. `stdout`, `none`, or a URL or file path also work |
| `log_format` | kv | HOW the trace is formatted: `kv` (Kyvvu API), `json`, or `otlp` |
| `incident_location` | (inherits trace sink) | WHERE incidents go. Same vocabulary as `log_location`; empty inherits the trace sink |
| `incident_format` | (inherits log_format) | HOW incidents are formatted: `kv`, `json`, or `otlp`. Empty inherits `log_format` |
| `log_full_content` | `false` | `false`: export tool `input` and `output` as `{redacted, bytes, sha256}` summaries, keeping structural properties (resource type, MCP names, classification, subagent links) and model metadata. `true`: export the full recorded input, output and properties. Local policy checks always use full input |
| `risk_classification` | limited | EU AI Act tier: `high`, `limited`, or `minimal` |
| `policy_file` | (empty = platform) | Path to a local manifest YAML the engine loads policies from, set by `kyvvu-claude setup --local`. A registered agent (with `api_key` + `agent_key`) fetches from the platform and this is ignored; switching to the platform clears it |
| `template_file` | (empty = built-in) | Path to a behavior template YAML that replaces the built-in `claude-code.template.yaml` (`kyvvu-claude set template-file PATH`). The bundled context and capture defaults remain available; an unloadable file fails `setup`/`set` |
| `policy_sync_interval_seconds` | 300 | How often the session's serve refreshes the policy set while sessions are active |
| `flush_threshold` | 100 | Flush after N pending steps (0 disables count-based flush) |
| `flush_interval_seconds` | 60 | How often pending steps are sent; an ended session's go at once (0 disables interval flush) |

`fail_mode` applies when the session serve cannot be used: `open` allows with a system message; `closed` denies `PreToolUse` and refuses `SessionStart`, including in monitor mode. Other hook events remain nonblocking. Hooks installed mid-session do not start a serve: until `SessionStart` runs, they apply `fail_mode` and explain that no serve is running. An old session without a verifiable clean empty stop is lost; use a new session id.

A running serve that gives no verdict always denies `PreToolUse` under `enforce` and allows it in monitor mode, regardless of `fail_mode`. This includes any non-2xx HTTP status, an empty 200 or 204 body, malformed JSON, a timeout after connecting, and an internal handler exception. An explicit JSON `{}` is an allow verdict. Hook work shares a deadline of 80% of the installed timeout; expiry after connecting follows this no-verdict rule, and failure before connecting follows `fail_mode`. Template mapping failures always deny. An unreadable or invalid configuration denies `PreToolUse`. Set the fallback with `kyvvu-claude setup --fail-mode closed` or `kyvvu-claude set fail-mode closed`.

## CLI commands

| Command | Description |
|---|---|
| `kyvvu-claude setup` | Configures kyvvu-claude and installs the hooks. Asks only for an API key, or nothing with `KV_API_KEY` or `--local`. `--monitor`, `--fail-mode`, `--agent-key`, `--environment`, `--owner`, `--api-url`, `--api-key`, and `--manifest` (with `--local`) all have options |
| `kyvvu-claude report [--since 30d] [--project PATH] [--manifest FILE] [--json]` | Replays past Claude Code sessions from `~/.claude/projects` and shows what the manifest would have denied or asked. Reads only; uploads nothing |
| `kyvvu-claude hooks install` | Install the hooks into `~/.claude/settings.json` (done by `setup`); `--project` writes `.claude/settings.json` in the current directory instead |
| `kyvvu-claude uninstall` | Remove the hooks from Claude Code settings, and remove a retired per-user sidecar service an earlier release left behind (`--project` removes only the current directory's hooks and leaves the service alone) |
| `kyvvu-claude status` | Show configuration, policy count, hook wiring, and every live, lost or cleanly stopped session |
| `kyvvu-claude set` | Change a saved option, for example `enforce true`, `fail-mode closed`, or `template-file PATH` |
| `kyvvu-claude set template-file PATH` | Replace the built-in behavior template with `PATH`; an unloadable file is refused |
| `kyvvu-claude policies` | Display cached policies as a table |
| `kyvvu-claude refresh` | Force a policy refresh from the API |

## Compatibility

kyvvu-claude governs Claude Code on macOS and Linux. It works with every Claude Code surface that reads `~/.claude/settings.json`:

- Claude Code CLI (`claude`)
- VS Code extension
- JetBrains plugin
- GitHub Actions (`anthropics/claude-code-action`), which reads `.claude/settings.json` from the repository

## Known limitations

- **macOS and Linux only.**
- **One `kyvvu-serve` runs at a time per Claude session.** `SessionStart` reuses a live generation or starts anew after a clean empty stop. A lost session cannot restart; hooks apply `fail_mode`. A running serve with no verdict denies `PreToolUse` under enforce and allows it in monitor mode.
- **Tool blocks deny the tool call but do not stop the session** — Claude Code continues reasoning and may try alternatives. This is consistent with how Claude Code handles permission denials.
- **LLM calls are observed, not blocked** — read from the session transcript (model name, token usage), so no policy can intercept one before inference.
- **LLM call capture may miss very short sessions** — the transcript is written asynchronously by Claude Code; in sessions under ~10 seconds, LLM calls may not appear in the trace.

### Input and approval enforcement contract

Matching [PreToolUse hooks run in parallel](https://code.claude.com/docs/en/hooks#configuration),
and [updatedInput replaces the entire input](https://code.claude.com/docs/en/hooks#pretooluse-decision-control).
Enforcement therefore denies calls as **unverifiable** when any foreign
`PreToolUse` or `PermissionRequest` handler can match the current tool, or hook
settings cannot be inspected. A matcher that cannot match this tool does not
prevent enforcement; unparseable matchers are treated as matching.
The check runs on every call and redelivery across user, project, repository
and main-checkout settings, file-based managed settings and drop-ins, enabled
plugins applicable to this project (including inline and mixed manifest hook
arrays), and skill/subagent frontmatter. Frontmatter definitions are conservatively
considered active because hook payloads do not identify the loaded definitions.
This harness integration reports `Tool input is unverifiable. Conflicting hooks: …`
with each handler's source path, plugin name and marketplace when applicable,
event, matcher and sanitized command (up to three handlers, then `+N more`).
Unreadable settings files are named under `Unreadable hook settings: …`; task
evidence keeps the full list in `properties.conflicting_hooks`. Remove or disable
the named hook or narrow its matcher so it does not match this tool, fix an
unreadable settings file, or run Kyvvu in monitor mode; then restart the Claude
Code session.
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

A hard policy denial refuses that tool call; Claude can continue with other calls.
The task stays open until the session ends. Under the integration acceptance
contract, a session containing a hard denial ends with `task.error` and
`hard policy block recovered by host`, even if Claude later finishes normally.
This preserves the failed policy outcome instead of reporting a successful
`task.end`. Gate requests and warnings are distinct from hard denials.
Denials also appear in `session.log` with the policy name and severity, never tool input.
Its terminal event matches the trace: `task.end` or `task.error`.

## Uninstalling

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

A per-user service an older release installed is unloaded and deleted by the next `kyvvu-claude setup` or `kyvvu-claude uninstall`; there is nothing to remove by hand.

## Troubleshooting

`kyvvu-claude status` and the Claude check in `kyvvu doctor` request the latest
session's serve, or an in-process build when no session exists. A server error
reports FAIL with its HTTP status or exception.

| Problem | Check |
|---|---|
| Hooks not firing | `kyvvu-claude status` names every hook event that is missing from `~/.claude/settings.json`; run `kyvvu-claude hooks install`. Hooks installed with `--project` are in that project's `.claude/settings.json`, which `status` reads only for the current directory |
| Nothing is being enforced | `kyvvu-claude status` prints the enforcement state and why, and the session banner says the same. A failed fetch keeps the last good set (stale); a rejected set, a wrong agent, an unreadable cache or a too-old client all read `NOT ENFORCING` and deny under `enforce`. `kyvvu-claude refresh` after fixing the cause |
| The policy set is for another agent | `status` flags a `MISMATCH` and names both ids. Run `kyvvu-claude setup` to register this machine again and fetch its policies |
| Agent not appearing in dashboard | kyvvu-claude caches its registration in `~/.kyvvu/registrations/<agent-key>.json`. Delete it and run `kyvvu-claude setup` again |
| LLM calls missing from trace | Captured from the transcript, which Claude Code writes asynchronously; a session under ~10 seconds may end before the call is on disk |
| A session's serve is not running | Hooks name the serve log and apply `fail_mode`. Only a clean empty stop permits restart on `SessionStart`; a lost session or clean stop with history requires a new Claude session id. Status and doctor inspect all sessions |
| After upgrading kyvvu-claude | Run `kyvvu-claude setup` again: it rewrites the hook commands and removes the retired per-user sidecar service an earlier release installed |

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-claude
python harnesses/kyvvu-claude/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory harnesses/kyvvu-claude python examples/offline.py
uv run --no-sync --directory harnesses/kyvvu-claude pytest tests/ -q
```

The example replays real hook messages locally. It prints `ALLOWED: ls -la` and
`BLOCKED: rm -rf / (body did not run)`. These strings are test payloads, never commands
to execute. The replay simulates the harness respecting a deny; it does not prove that a
live harness respects it.
