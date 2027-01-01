# Claude Code

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Install `kyvvu-claude` to get its standalone commands and Claude Code hooks. It uses `kyvvu-engine[serve]` and runs without the platform CLI. When both packages share an environment, its entry point also adds `kyvvu claude` commands to the CLI. Every tool call (Bash, Read, Write, Edit, and the rest) is evaluated against Kyvvu policies before it runs, and all tool calls are recorded as a behavioral audit trail (the client computes chain v1 through the engine; the platform verifies the chain on ingestion).

Unlike framework integrations built on the decorator integration (LangChain, LangGraph, CrewAI and Pydantic AI), kyvvu-claude does not wrap your code — it operates via Claude Code's hook system, so it works with any Claude Code session without code changes.

The `kind` field identifies the AAG action: `task.*` marks task boundaries,
and `step.*` describes an operation such as `step.exec` or `step.resource`.

## Install

<!-- sample: claude-cli/install -->
```bash
uv tool install kyvvu-claude
```
<!-- /sample -->

Requires Python 3.11+ and macOS or Linux.

Install the integration and run setup:

<!-- sample: claude-cli/quick -->
```bash
uv tool install kyvvu-claude
kyvvu-claude setup
```
<!-- /sample -->

`kyvvu connect` makes an API key and writes it to `.env`, with the agent key that it works for. kyvvu-claude does not read `.env`, because that file belongs to the project Claude Code works on. Give it to setup yourself:

```bash
kyvvu connect
uv run --no-project --env-file .env kyvvu-claude setup
```

Use the same command when you run setup again. If uv warns that it cannot parse `.env`, set `KV_API_KEY` and `KV_AGENT_KEY` in your shell instead. Without `KV_API_KEY`, setup uses the saved key or asks for one.

Setup then registers this machine as an agent, installs the Claude Code hooks and shows what the policies would have flagged in your Claude Code sessions of the last 30 days. Every new Claude Code session is governed from then on.

To use the CLI plugin, install both packages in the same environment with
`pip install kyvvu-cli kyvvu-claude` (or `uv tool install kyvvu-cli --with kyvvu-claude`).
With those packages installed together, `kyvvu claude setup` runs terminal email confirmation
when no key is configured.

To use kyvvu-claude without an account, run `kyvvu-claude setup --local`. Local setup defaults to `development`, as does `kyvvu try`; `--environment` or `KV_ENVIRONMENT` can override it. It enforces the bundled Claude Code Safety manifest, writes the trace to `~/.kyvvu/integrations/claude-code/trace.jsonl` and uses no network.

Add `--monitor` to either command to log violations without denying or asking. `kyvvu-claude status` shows what is configured and whether every hook event is wired.

## Example

Examples are not included in wheels. Clone the source and install the integration:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations/harnesses/kyvvu-claude
python -m pip install kyvvu-claude
```

From that directory:

```bash
python examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `ls -la`, and blocks `rm -rf /` before its body runs. Only the allowed operation appears in the returned execution list.

A hard policy denial refuses that tool call; Claude can continue with other calls.
The task stays open until the session ends. Under the integration acceptance
contract, a session containing a hard denial ends with `task.error` and
`hard policy block recovered by host`, even if Claude later finishes normally.
This preserves the failed policy outcome instead of reporting a successful
`task.end`. Gate requests and warnings are distinct from hard denials.
Denials also appear in `session.log` with the policy name and severity, never tool input.
Its terminal event matches the trace: `task.end` or `task.error`.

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

A clean stop records only whether the task was empty: no steps beyond `task.start` and no open intents, or successfully ended by `SessionEnd`. The decision and task eviction share the engine task lock. No history file is written or replayed. Only a clean empty stop permits a later `SessionStart` for that id to start a new serve. A duplicate `SessionStart` while running reuses the same serve and task.

An unclean death, identity mismatch, reboot while running, or engine task expiry inside a live serve loses the session. A clean stop that had history also ends governance permanently for that session id. Every later hook, including any `SessionStart`, applies `fail_mode`, names the reason and serve log, and tells the user to start a new Claude session for governed work. No hook starts a replacement serve for that id. Unexported steps from a lost process are not recovered. After `serve_idle_exit_seconds` (one hour by default) without a request, idle exit ends governance for a session that had history; resuming requires a new Claude session. Status and doctor inspect every session: crash losses and clean stops with history are failures because governance is unavailable for those ids; clean empty stops are informational.

## Enriching the AAG with your own template

See [Templates](https://docs.kyvvu.com/concepts/templates/) for context keys and match declarations.

The behavior template (`kyvvu_claude/templates/claude-code.template.yaml`) is the one place that turns a Claude Code tool call into an AAG action. You can replace it with your own to add properties a policy can act on.

1. Copy the built-in template out of the installed package to a file of your own, for example `my-template.yaml`.

2. Add or change a rule. For example, tag a specific MCP tool so a policy can single it out — put the rule **before** `mcp_dynamic`, since rules are first-match:

<!-- sample: claude-cli/github-issue-rule -->
```yaml
- id: github_issue
  match: {tool_name: "mcp__github__create_issue"}
  behavior: {kind: "step.resource", verb: "POST", step_name: "{{ tool_name }}", properties: {target: {resource_type: "ticket", mcp_server: "github", mcp_tool: "create_issue"}}}
```
<!-- /sample -->

   Rules match by equality on the facts listed in [What Kyvvu sees](#what-kyvvu-sees), so a rule selects a tool, not part of a command.

3. Activate it:

<!-- sample: claude-cli/template -->
```bash
kyvvu-claude set template-file my-template.yaml
```
<!-- /sample -->

The file **replaces** the built-in template; it does not extend it, so start from a copy and keep the rules you still need. Existing user templates retain the bundled template's derived context and capture defaults. Format 2 templates can override `context` and `finalize` as well as replacing rules. A template that cannot be loaded fails `setup` and `set` with the load error rather than on the first governed tool call. See [Write a template](https://docs.kyvvu.com/how-to/template-authoring/) for the rule grammar.

## Default policies

A registered agent enforces the manifests assigned to it on the platform. With `--local`, kyvvu-claude enforces the Claude Code Safety manifest bundled with the package. Registration assigns nothing. In platform mode, choose **Claude Code Safety** from the catalogue and assign it to the agent. You can also assign **EU AI Act minimal** if those policies suit your agent. The local example is Claude Code Safety:

| manifest | what it does |
|---|---|
| Claude Code Safety | credential exfiltration after a secret read, destructive commands (`rm -rf /`, `git push --force`, `git reset --hard`), project containment, persistence and self-protection |
| EU AI Act minimal/limited risk | registration documentation and Article 50 transparency |

Claude Code Safety is designed for Claude Code tool events. Choose manifests whose policies fit the events your integration emits; the platform never selects a profile from integration metadata.

The engine verdict and harness permission checks decide what the developer is shown:

| Engine verdict | Hook decision | What Claude Code is told |
|---|---|---|
| allow | allow | The tool call runs. |
| warn | ask | Claude Code prompts because it cannot show a warning without stopping. |
| gate-only block | ask or deny | Ask requires default permission mode and verifiable hook settings; the native answer cannot pass a Kyvvu human gate. |
| other block | deny | The tool call is denied. |

The Claude Code Safety manifest **blocks** data leaving the machine after a secret was read (shell network commands, web requests, MCP writes, and a network command naming a secret file), irreversible destruction (recursive deletes of `/`, home, parent traversals and system directories, and a force push to `main` or `master`), and persistence and self-protection (writes to credential stores, shell start-up files and system directories, and any change to kyvvu-claude's own state or Claude Code's settings). It **asks** before `git reset --hard`, other force pushes, writes outside the project, `sudo`, piping a download into a shell (`curl … | sh`), and publishing a package. Secret reads proceed without an approval prompt and are **recorded** with their secret classification, which also arms the tainted-path policies below for the full task history retained by the pinned engine.

The policies deny or ask when `enforce` is `true`. In monitor mode (`--monitor`) they are evaluated and violations recorded, but nothing is denied or asked. Run `kyvvu-claude policies`, or open the agent in the dashboard (showing its assignments), for the current list. Unassigning a manifest removes its policies; see [Manifests](https://docs.kyvvu.com/concepts/manifests).

### Adding more manifests

To assign a manifest, use the dashboard (**Manifests**, then assign the manifest to the agent) or the `kyvvu` command line you installed `kyvvu-claude` with:

For the platform commands below, install the CLI separately with `uv tool install kyvvu-cli`.

<!-- sample: claude-cli/additional -->
```bash
kyvvu connect                               # connect the CLI to your workspace
kyvvu-claude status                          # the "Agent key" line names the agent
kyvvu manifest list                         # the REPO ID and FILE of what you can assign
kyvvu agent assign --agent-id claude-code-laptop-ada --repo-id 1 --manifest manifests/operational/demo.yaml
```
<!-- /sample -->

`--agent-id` takes the agent key from `kyvvu-claude status` or the `Agent ID` beside it. The new policies reach a session soon after it starts, a running one within `policy_sync_interval_seconds`, and both straight away with `kyvvu-claude refresh`. See [`kyvvu agent assign`](https://docs.kyvvu.com/how-to/cli-inspect#kyvvu-agent-assign).

## Tainted-path enforcement

A secret read taints the task. After it, network commands, web requests and MCP writes are denied; reads, edits and local commands stay allowed. Use `/clear` in Claude Code to start a new session and reset the taint.

The pinned engine retains the full task history until the task ends or is evicted. `enforcement_history_limit` is currently ignored; secret reads do not age out after 10,000 steps. The engine expires tasks after 3,600 seconds without task activity, independently of HTTP health requests or the serve idle timeout. Once that task is no longer open, the integration treats the session as lost and requires a new Claude session for governed work.

### What this does not prevent

For Bash calls, kyvvu-claude uses regular expressions over the command text to infer secret-file reads and write targets. This is a best-effort signal, not a shell security boundary. A `python -c` or here-doc program can write outside the project without a detected target. Writes hidden behind `bash -c`, `eval`, `xargs`, or base64-decoded commands can do the same. Secret reads through a variable, split quotes such as `cat .en''v`, command substitution such as `env $(cat .en''v)`, or backticks can escape classification. The reverse also happens: `echo "value > /etc/hosts"` only prints text, but the `>` inside quotes is treated as a redirect and can trigger a false block.

Use OS controls alongside the hook: a read-only bind mount over protected paths, a restricted `PATH`, network egress controls, and an agent user that cannot read secret files. We intentionally do not add a shell parser because syntactic parsing still cannot resolve `eval`, variables, or decoded commands at runtime.

## Enforcement

### Check for other hooks first

Before relying on enforcement, remove applicable foreign `PreToolUse` and `PermissionRequest` hooks. Kyvvu denies the call as unverifiable when another handler can change its input or answer its permission request, or settings cannot be inspected. Nonmatching handlers do not prevent enforcement. Only the current installed Kyvvu executable is trusted; use `kyvvu-claude setup --repair` to repair stale paths. Monitor mode observes only.

The check covers user, project, repository-root and main-checkout settings, file-based managed settings and drop-ins, enabled applicable plugins and registered marketplaces, and skill/subagent frontmatter. Session `--settings`, unregistered `--plugin-dir`, server/MDM/registry managed settings, injected hooks and mods absent from discoverable files are unsupported enforcement sources. Configuration must remain trusted and stable; concurrent writers cannot be prevented. Full matcher and plugin inspection details appear under [Decisions that cannot be enforced](#decisions-that-cannot-be-enforced-and-fallback-behavior).

When a policy denies a tool call:

1. kyvvu-claude returns `permissionDecision: "deny"` to Claude Code

2. Claude Code shows the block reason to the user and the model

3. The blocked step is recorded in the audit trail with `output.status = "blocked"`

4. An incident is sent to the incident sink (the Kyvvu API by default)

5. The model continues reasoning, and may try alternative approaches

Tool blocks **deny the specific tool call** but **do not stop the session**. This is consistent with how Claude Code handles permission denials from users. Every `warn` returns `permissionDecision: "ask"`, so Claude Code shows the warning in its permission prompt before running the call. A block caused only by gate requirements also asks; every other block denies.

## Configuration

All settings are in `~/.kyvvu/integrations/claude-code/config.json`, written by `kyvvu-claude setup`:

| Setting | Default | Description |
|---|---|---|
| `api_url` | `https://platform.kyvvu.com` | Kyvvu API URL |
| `agent_key` | `claude-code-<hostname>-<user>` | The key the agent registers under. Set with `kyvvu-claude setup --agent-key` |
| `owner_id` | (empty = the API key owner) | Email of the workspace member accountable for the agent, sent as `owner_id` at registration. Set with `kyvvu-claude setup --owner` |
| `environment` | development with `--local`, otherwise production | `development`, `qa`, `staging` or `production`; `KV_ENVIRONMENT` is the default and a saved value wins. Set with `kyvvu-claude setup --environment` |
| `enforce` | `true` | `true` denies and asks on violations; `false` (monitor) evaluates and records but allows. `--monitor` sets it false |
| `fail_mode` | open | When the session serve is unavailable: `open` allows with a message; `closed` denies `PreToolUse` and refuses `SessionStart`, including in monitor mode. A running serve with no verdict uses enforce/monitor instead |
| `log_location` | auto | WHERE the trace goes. `auto` follows the policy source: the platform for a registered agent, a local file for `--local`. `stdout` prints the trace; a file path keeps it locally |
| `log_full_content` | `false` | `false` exports tool input and output as `{redacted, bytes, sha256}` summaries; `true` exports the full recorded input, output and properties. Local policy checks always use full input |
| `risk_classification` | `limited` | EU AI Act tier: `high`, `limited`, or `minimal` |
| `policy_file` | (empty = platform) | Path to a local manifest YAML the engine loads policies from, set by `kyvvu-claude setup --local`. A registered agent fetches from the platform and this is ignored; switching to the platform clears it |
| `template_file` | (empty = built-in) | Path to a behavior template YAML that replaces the built-in `claude-code.template.yaml`. Set with `kyvvu-claude set template-file PATH`. The bundled context and capture defaults remain available; an unloadable file fails `setup`/`set` |
| `serve_idle_exit_seconds` | `3600` | How long the session's `kyvvu-serve` runs without a request before stopping itself (`kyvvu-serve --idle-exit`), for a session that ended without a `SessionEnd`. Set with `kyvvu-claude set serve-idle-exit-seconds N` |
| `policy_sync_interval_seconds` | `300` | How often the session's serve refreshes the policy set while sessions are active |
| `flush_threshold` | `100` | Flush logs every N steps (0 = no count-based flush) |
| `flush_interval_seconds` | `60` | How often pending steps are sent; an ended session's go at once (0 = no interval flush) |
| `enforcement_history_limit` | `10000` | Compatibility setting; ignored by the pinned engine, which retains the full task history until end or eviction |

`fail_mode` applies when the session serve cannot be used: `open` allows with a system message; `closed` denies `PreToolUse` and refuses `SessionStart`, including in monitor mode. Other hook events remain nonblocking. Hooks installed mid-session do not start a serve: until `SessionStart` runs, they apply `fail_mode` and explain that no serve is running. An old session without a verifiable clean empty stop is lost; use a new session id.

A running serve that gives no verdict always denies `PreToolUse` under `enforce` and allows it in monitor mode, regardless of `fail_mode`. This includes any non-2xx HTTP status, an empty 200 or 204 body, malformed JSON, a timeout after connecting, and an internal handler exception. An explicit JSON `{}` is an allow verdict. Hook work shares a deadline of 80% of the installed timeout; expiry after connecting follows this no-verdict rule, and failure before connecting follows `fail_mode`. Template mapping failures always deny. An unreadable or invalid configuration denies `PreToolUse`. Set the fallback with `kyvvu-claude setup --fail-mode closed` or `kyvvu-claude set fail-mode closed`.

One setting is not in `config.json` but read from the environment Claude Code runs its hooks in:

| Variable | Default | Description |
|---|---|---|
| `KV_POLICY_CACHE_MAX_AGE_SECONDS` | `86400` | `policy_cache_max_age_seconds`: how long a cached policy answer counts as current. Past it, a set that could not be refreshed is reported as stale, and a cached "no policies configured" stops being honoured as an allow in enforce mode |

## CLI reference

Every `kyvvu-claude` command and its options are in the [Claude CLI and hooks reference](https://docs.kyvvu.com/reference/generated/claude/).

## Troubleshooting

### A session's serve is not running

Hooks name the serve log and apply `fail_mode`. Only a clean empty stop permits restart on `SessionStart`; a lost session or clean stop with history requires a new Claude session id. Status and doctor inspect all sessions. Run `kyvvu-claude setup --repair` to repair hook commands; repair does not recover lost history.

### Nothing is being enforced

A session says how many policies are in force, and *why* when the answer is none. The states are distinct, and they need different fixes:

| Session banner / `status` | What happened | Fix |
|---|---|---|
| `Policies: N loaded` | N policies are being applied. | — |
| `Policies: N loaded (cache not refreshed)` | The last fetch failed; the last known set is still being applied. | `kyvvu-claude refresh` when the API is reachable again. |
| **`UPGRADE REQUIRED`** / `Policies: N loaded (kyvvu-claude too old to refresh them)` | The platform refused this kyvvu-claude as too old to serve (`426 client_upgrade_required`). The N cached policies are still enforced, but they will not be refreshed. | `uv tool upgrade kyvvu-claude` (uv tool install) or `pip install -U kyvvu-claude` (pip/project install), then `kyvvu-claude refresh`. |
| `No policies are configured for this agent` | The platform answered, and this agent has nothing assigned. | Assign a manifest or create a policy. |
| **`NOT ENFORCING`** — the last recorded fetch did not succeed | A fetch failed and there was no usable cache. No tool call is being checked. | Check `api_url`, the API key and network reachability, then `kyvvu-claude refresh`. |
| **`NOT ENFORCING`** — the policy set was REJECTED | The set arrived but a policy in it could not be loaded (unknown `rule_type`, invalid or missing params, a duplicate name, a regex that does not compile). A set loads whole or not at all. | Fix the policy definitions named in the message; `kyvvu-claude status` shows the detail. |
| **`NOT ENFORCING`** — the platform refused this kyvvu-claude as too old; `Policies: NONE LOADED (kyvvu-claude is too old for this platform)` | The platform refused this version (`426 client_upgrade_required`) and there is no cached set to fall back on. No tool call is being checked. | `uv tool upgrade kyvvu-claude` (uv tool install) or `pip install -U kyvvu-claude` (pip/project install), then `kyvvu-claude refresh`. |
| **`NOT ENFORCING`** — the cached policy set was served for ANOTHER agent | The cache holds the set the platform served for one agent and the config names another. No tool call is being checked. See [below](#the-policy-set-is-for-another-agent). | `kyvvu-claude setup`; `kyvvu-claude status` shows both ids. |
| **`NOT ENFORCING`** — the policy cache could not be read | The cache file exists and is corrupt, unreadable or not a policy list. | Delete `~/.kyvvu/integrations/claude-code/policy_cache.json` and start a new session, or `kyvvu-claude refresh`. |

`kyvvu-claude status` prints the same verdict, and the session log records an
unchecked tool call as `UNCHECKED`, never `ALLOWED`.

In **enforce** mode, every `NOT ENFORCING` row *denies* every tool call rather
than allowing it unchecked — including a corrupt cache: a
session that cannot read its policies is in exactly the position of one that
never had any. `No policies are configured` stays an allow in both modes, so a
workspace with nothing assigned yet remains usable, and it keeps that
tolerance across a failed refresh for as long as the recorded answer is within
`policy_cache_max_age_seconds`.

### The policy set is for another agent

Every hook evaluates under the `agent_id` in `~/.kyvvu/integrations/claude-code/config.json`, and the platform's agent-specific policies, apply only to the agent they were served for. The policy cache records that agent, and every hook compares it with the configured one. They disagree when the agent was deleted and registered again on the platform, when `kyvvu-claude setup` registered another agent and its policy refresh failed, or when the config was edited by hand or copied from another machine. `status` flags a `MISMATCH` and names both ids. In **enforce** mode every tool call is denied until it is fixed; in monitor mode tool calls run and are logged `UNCHECKED`. To recover, run `kyvvu-claude setup`: it registers this machine's agent again, saves the id the platform returns, and fetches that agent's policies.

### Hooks not firing

`kyvvu-claude status` and the Claude check in `kyvvu doctor` request the latest
session's serve, or an in-process build when no session exists. HTTP errors and
exceptions report FAIL with the cause. They also check `~/.claude/settings.json` and name every hook event that is missing, including one whose command names a missing `kyvvu-claude-hook` script (a moved or rebuilt environment). If any are, run `kyvvu-claude hooks install`, which writes the path of the script the installer actually placed, wherever the installer put it: a virtualenv, `~/.local/bin` for a user install, or a `uv tool` environment. Hooks installed with `--project` are in `.claude/settings.json` of that project, which `status` reads only for the current directory.

### Agent not appearing in dashboard

kyvvu-claude caches its registration in `~/.kyvvu/registrations/<agent-key>.json` and skips the API call while nothing in the registration has changed. Clear it and run setup again:

<!-- sample: claude-cli/recover -->
```bash
rm -f ~/.kyvvu/registrations/claude-code-laptop-ada.json
kyvvu-claude setup
```
<!-- /sample -->

`rm -rf ~/.kyvvu/integrations/claude-code` also works, but deletes the configuration, the policy cache and the session state along with it.

### LLM calls missing from trace

LLM calls are captured from Claude Code's session transcript. In very short sessions (under ~10 seconds), the transcript may not be flushed to disk before the hook reads it. This is a known limitation.

The integration stores its API URL and key in `~/.kyvvu/integrations/claude-code/config.json`. Setup reuses those settings unless flags or environment variables override them. It never reads the CLI login at `~/.kyvvu/config.toml`.

To also use `kyvvu claude setup` and plugin diagnostics, install both in one environment, for example `uv tool install --with kyvvu-claude kyvvu-cli`.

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

The verb for a dynamic `mcp__server__tool` is a heuristic over its name, from the write words declared in the behavior template. The name is split into words at `_`, `.`, `/`, `-`, `:` and camelCase boundaries, case-insensitively, and the first word on the list decides the verb: `delete` and `remove` give `DELETE`; `update`, `patch`, `set`, `edit`, `rename`, `move` and `put` give `PATCH`; `write`, `create`, `add`, `push`, `post`, `send`, `upload`, `comment`, `publish`, `merge`, `submit`, `share`, `reply`, `assign`, `invite`, `transfer`, `fork`, `star`, `append`, `insert`, `upsert`, `save`, `store`, `commit`, `deploy`, `execute`, `run` and `trigger` give `POST`. So `mcp__github__add_comment` and `mcp__slack__post_message` are writes. A name with no word on the list counts as a read (`GET`), so after a secret read an MCP tool that writes under some other name is allowed. To reclassify a specific tool, add a template rule for it before `mcp_dynamic` (see [Enriching the AAG with your own template](#enriching-the-aag-with-your-own-template)).

A file is classified `data.classification=secret` when its path matches a secret pattern — `.env` and `.env.<name>` (but not `.env.example`, `.env.sample`, `.env.template`), `.pem`, `.key`, `.p12`, `.pfx`, `.secret`, `.credentials`, `.pgpass`, `.netrc`, `~/.aws/credentials`, and `~/.ssh/id_*` private keys. Through Bash, a secret read is a **heuristic**, recognised from an explicit list rather than from any command that names a secret file: one of `cat`, `less`, `more`, `head`, `tail`, `cp`, `mv`, `xxd`, `base64`, `od`, `strings`, `grep`, `egrep`, `fgrep`, `rg`, `ag`, `source`, `.`, `sed`, `awk`, `jq`, `yq`, `diff`, `cmp`, `sort`, `uniq`, `cut`, `tr`, `wc`, `nl`, `tac`, `rev`, `paste` or `column` with a secret file among its arguments (directly or through `xargs`), `dd if=` a secret file, a `<` input redirect from one for any command, or `python`, `node`, `ruby` or `perl` with an inline `-c`/`-e` program whose text names one. A secret read through any other command (`perl script.pl` that opens `.env`) or through shell indirection (variables, `eval`, encoded commands) is not recognised and does not arm the taint, and `ls .env` names a secret but reads nothing. `Glob` and `Grep` read a secret when their `path` or `glob` names one, not when only Grep's search `pattern` contains `.env`. For secrets that must never leave the machine, use OS file permissions as well. A Bash shell write (`>`, `>>`, `tee`, `cp`, `mv`, `dd of=`, `sed -i`) sets `target.host` so containment policies apply to shell writes, not only to the `Write` and `Edit` tools.

Model calls are recorded as `step.model` with metadata only — model name, token usage, stop reason and proposed tool names (`output.proposed_tools`); no conversation content. Tool arguments for every tool, including unknown tools, are recorded under `input`.

### Gaps

What kyvvu-claude does not see or cannot act on:

- AAG kinds the template never emits. No rule emits `step.credential`, and AAG has no `step.memory` kind, so policies on either never fire for kyvvu-claude.
- Events captured but not governed. Model calls (`step.model`) are read from the transcript after the fact, so a policy cannot stop one. The `Notification`, `UserPromptSubmit`, `Stop` and `PreCompact` hooks are not installed, so those events are not seen at all.
- No event at all for what a Bash command does beyond its text. Detection is a regular expression over the command string, so a variable, `eval`, `base64` or `python -c` evades it, and a network call from inside a program the agent runs is not seen. A secret read is recognised only from the list of reading commands above.
- The pinned engine retains full task history until end or eviction; `enforcement_history_limit` is ignored. Task expiry loses governance for that session; start a new Claude session. See [Tainted-path enforcement](#tainted-path-enforcement).
- Hooks installed mid-session apply `fail_mode` until `SessionStart`. They do not reconstruct tool calls made before installation.
- Decisions that cannot be enforced as such. A deny stops the tool call, not the session: Claude Code continues and may try another route. A `step.gate` from `AskUserQuestion` is recorded without a decision, so it does not satisfy `step_requires_gate`.
- A session already open when you install the hooks is governed only from that point on. It never receives a `SessionStart`, so its first governed tool call opens the trail with a `task.start` marker and governance begins there; tool calls it already made are not recorded, and model calls from before the install are not replayed. For a complete trail, run `/clear` or start a fresh Claude Code session after `kyvvu-claude setup`.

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

kyvvu-claude governs Claude Code on macOS and Linux. It works with every Claude Code surface that reads `~/.claude/settings.json`:

- Claude Code CLI
- VS Code extension
- JetBrains plugin
- GitHub Actions (`anthropics/claude-code-action`)

## Known limitations

### AAG action kinds and verbs never emitted

The default template never emits resource DELETE or credential POST/PATCH/DELETE. It records AskUserQuestion as a gate, but answering an arbitrary question does not pass a policy gate. Session boundaries and transcript model calls pass through the same behavior template as tool calls. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

See the generated table above for individual events and reasons, and [LangChain capture conventions](https://docs.kyvvu.com/integrations/langchain/#captured-but-ignored-events-and-reasons).

### Operations with no event

Model internals and actions that do not trigger installed hooks cannot be inspected. Tool inputs are intent; they cannot prove every operation a shell command actually performs.

### Decisions that cannot be enforced and fallback behavior

Input above the engine's payload limit is denied before the action runs.

Allow continues; warn asks because Claude Code cannot show the warning without stopping. A blocked call is offered `ask` only when a human passing gate could satisfy every violated policy, `permission_mode` is `default`, and no applicable foreign `PermissionRequest` hook is detected (user, project, repository-root and main-checkout local settings, file-based managed settings and drop-ins, enabled/applicable plugin hooks and skill/subagent frontmatter); otherwise it is denied. What the human answers in Claude Code is not recorded as a Kyvvu gate: an execution after `ask` is recorded with its result and an `agent_native_unverified` annotation without a decision, so later `step_requires_gate` policies still block. Other blocks deny. Hook work shares a deadline of 80% of the installed hook timeout. Expiry after connecting denies under enforce and allows in monitor mode; before connecting it uses `fail_mode`. Template mapping failures always deny. Post-action hooks cannot undo completed effects.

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

A hard policy denial is retained by the session sidecar: even if Claude
recovers and finishes its response, session closure records `task.error`.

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
