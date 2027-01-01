# Changelog

## [Unreleased]

- **Fixed:** the hooks and `kyvvu-serve` no longer read `.env` in the project. A `.env` that is a folder, not readable or
  not UTF-8 made every hook crash, and Claude Code then ran the tool. `KV_*` lines in it could end the task of a session,
  and with the default `fail_mode` its calls were then allowed.
- **Fixed:** the process that starts `kyvvu-serve` no longer runs a `tempfile.py` of the project. Such a file could stop
  `kyvvu-serve` from starting, and with the default `fail_mode` every call was then allowed.
- **Changed:** `kyvvu-claude setup` no longer reads `.env` either, so a project cannot replace the saved API key. After
  `kyvvu connect`, run `uv run --no-project --env-file .env kyvvu-claude setup`.

## [2.1.2] - 2026-12-30

2.1.0 and 2.1.1 were not published to PyPI; their entries below apply to this release.

- **Fixed:** `setup --local --manifest FILE` no longer crashes on a manifest name with square brackets.

## [2.1.1] - 2026-12-30

- **Fixed:** `setup --local --manifest FILE` prints the name of that manifest, not "Claude Code Safety".

## [2.1.0] - 2026-12-29

- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- Add `read-only.yaml` and `no-network.yaml`.
- Explain in `claude-code-safety.yaml` what it does, what it does not see and how to use it.
- **Changed:** `claude-code-safety.yaml` 2.1.0 also sees a dangerous command on a second line, such as `ls` followed by `rm -rf /`.
  A line of text that looks like such a command, for example in a commit message, is blocked too.
- **Added:** what comes from the web or an MCP server has `target.trust: external`: `WebFetch`, `WebSearch`,
  `ListMcpResourcesTool`, `ReadMcpResourceTool` and every MCP tool that reads. A manifest that already has a policy on
  `target.trust: external` now also applies to these steps.
- **Breaking for a custom template:** the context keys that only helped to write the expressions are gone, such as
  `secret_path_pattern`, `bash_write_patterns` and `mcp_words`. A template that uses them needs `secret_files`, `classification` or `write_target` instead.

## [2.0.1] - Unreleased

- Release 2.0, rebuilt with the engine 2.0.2 release. 2.0.0 was a release candidate and was never published.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.
- Move `agents/` packages to `harnesses/`, replace integration kind and display key `agent` with `harness`, and use `kyvvu_engine.harness_decision` instead of `agent_decision`. Distribution names and release tags stay unchanged.

- Persist session serve generations and verified process identities; permit restart only after clean empty stops and permanently report ended governance after stops with history, unclean death, or engine task expiry. SessionStart is required after mid-session installation.
- Deny every no-verdict response from a running serve under enforcement, including HTTP errors, empty bodies, timeouts and handler exceptions; allow them in monitor mode. Check all sessions in status and doctor.

- Deny unverifiable tool calls alongside foreign PreToolUse or PermissionRequest hooks,
  including previously policy-allowed calls; inspect discovered settings on every delivery.
- Verify final-input refusal and native approval isolation with the real Claude Code
  executable and a deterministic local provider, including sibling action-bound calls.


- Avoid repeated scanning of long shell arguments when detecting secret reads.

- Move the complete event mapping into the behavior template using template format 2. Capture and decisions retain their existing behavior; legacy user templates retain their derived context.

- Define stable command exit codes 0–5. Setup returns 5 for a missing or rejected API key, retaining 1 for other registration failures. The hook protocol is unchanged.
- Add integration metadata, the standard documentation and skill placeholders, and an offline example using the packaged manifest.
- Move the bundled behavior template into `templates/`, preserving template discovery names.
- Hooks forward events to the session sidecar and hold no task state. All warnings use the native permission prompt; gate-only blocks ask, and other blocks deny. Native prompts and executions produce unverified annotations without a decision; they never pass human gates.

- **Fixed:** `kyvvu-claude setup` opens the dashboard root and directs you to sign in and select Workspace → API Keys in the sidebar.
- Add `kyvvu-claude uninstall` and `kyvvu claude uninstall` to remove Kyvvu hooks while preserving other settings and commands in shared hook matchers. Repeated removal leaves the settings file untouched. `hooks remove` remains available.

If you previously installed `kyvvu-cli[claude-code]`, CLI 2.0 removes that extra.
Install the standalone integration and repair the existing Claude Code hook paths:

```bash
uv tool install kyvvu-claude
kyvvu-claude setup --repair
```

Repair preserves your registration and integration configuration, repoints existing
user and current-project hooks, and is safe to repeat. Run it from each project
that has its own `.claude/settings.json`.

- Install and run without the platform CLI using `kyvvu-claude`; setup keeps connection settings in its own config and diagnostics return plain data.

- Ship Claude Code Safety in manifests/. Platform sessions use assigned policies or their last good cache, and refuse startup without either.

- Start session sidecars with `kyvvu-serve` from `kyvvu-engine[serve]`.

All notable changes to `kyvvu-claude` are documented in this file.

This file starts at 0.4.0. Releases 0.1.0 through 0.3.0 shipped without a
changelog; their contents are recoverable from the `claude-v*` tags and the
commit history rather than reconstructed here.

---

## [Unreleased]

- **Breaking:** A completed `AskUserQuestion` no longer records `output.decision: pass`. It is recorded as a human gate without a decision.

## [1.1.0] - 2026-11-13

Released with the 1.1.0 release set; requires `kyvvu-engine`, `kyvvu-cli`, `kyvvu-baseline` and `kyvvu-templates` 1.1.0.

- **Changed:** each Claude Code session is governed by its own `kyvvu serve`, started at SessionStart over a private Unix socket with a per-session token and stopped at SessionEnd (or by its idle exit, one hour by default, `serve_idle_exit_seconds`). The hooks map each event to an AAG behavior and call the serve's `/evaluate`, `/record` and `/end_task`; the engine in the serve owns the task history and the trace export.
- **Changed:** a serve that cannot be reached or refuses a call is the configured `fail_mode` verdict, naming the serve's log; there is no fall-back to an in-process engine.
- **Removed:** the on-disk step journal, its replay and the hooks' own export; session files keep only the task id, the transcript cursor and spawn links. A session file from 1.0.0 is read as is.
- **Changed:** Claude Code Safety 2.0 is the default profile: verdicts and secret handling reworked, more shell reads of secrets recognised, and one MCP write list shared with kyvvu-acs.
- **Added:** `kyvvu claude setup --local` enforces the bundled profile with no account and no network; `kyvvu claude report` summarises the local trace and uploads nothing.
- **Fixed:** the hook command names the `kyvvu-claude-hook` script the installer actually placed (a virtualenv, `~/.local/bin` for a user install, or a `uv tool` environment). It used to name the interpreter's default scripts directory, which on a `pip install` without root is a file that does not exist; `kyvvu claude status` and `kyvvu doctor` now report such a hook as missing, and the next `kyvvu claude` command repoints it.
- **Fixed:** the session's serve creates its files (pid file, serve log, the `--local` trace) private, mode 0600, whatever umask Claude Code runs the hooks with.
- **Fixed:** `claude --resume` after the session's serve exited re-opens the task on the new serve instead of denying every tool call; a redelivered PreToolUse keeps the verdict it got.

## [1.0.0] - 2026-10-30

Released with `kyvvu-engine` 1.0.0; 0.8.0 was never published, and its
changes ship here.

- **Changed:** depends on `kyvvu-templates>=1.0.0,<2.0.0`, which now ships
  the behavior templates the engine no longer exports.

- **Breaking:** the standalone `kyvvu-claude` command is removed. Use
  `kyvvu claude setup`, `kyvvu claude status`, `kyvvu claude refresh`,
  `kyvvu claude set`, `kyvvu claude hooks install`, and
  `kyvvu claude hooks remove`. Setup reuses the API URL saved by
  `kyvvu login`; the agent API key comes from `--api-key`, `KV_API_KEY` or a
  prompt.
  `kyvvu-claude` is installed with `uv tool install "kyvvu-cli[claude-code]"` and
  requires `kyvvu-cli>=1.0.0,<2.0.0`.
- **Changed:** the installed hooks call the `kyvvu-claude-hook` script by its
  absolute path, and hooks written by an earlier release are repointed to it.
- **Changed:** per-user state moves from `~/.kyvvu-claude` to
  `~/.kyvvu/integrations/claude-code`. The first `kyvvu claude` command moves
  every file across unchanged; a file already in the new directory is kept.
- **Changed:** registration, policy fetch, trace and incident delivery go
  through the engine's `PlatformClient`, and tool inputs and outputs are
  recorded with the engine's capture functions.

- **Changed:** requires `kyvvu-engine>=1.0.0,<2.0.0`.
- **Breaking:** requires Python 3.11 or newer (`requires-python = ">=3.11"`), with `kyvvu-engine` 1.0. On 3.10, pip keeps resolving the newest 0.x release.

- **Added:** `_flush_logs` sends `seq` and `hash` on every step (the engine's v1 hash chain). Each hook is a new process, so the chain head is kept in the task's `.delivered` cursor file, written in the same atomic replace as the acknowledged step and only after the API's 201: a batch that was not acknowledged is chained identically when it is resent under the same delivery key. When a split flush is accepted in part, the cursor advances past the batches the API took. A cursor written by an older release has no head, and the rest of that task is sent without `hash` (the platform computes its chain).

- **Fixed:** a cached policy set served for another agent than the
  config names no longer passes for enforcement. The policy cache records the
  served `agent_id` and `agent_key` (`policy_cache.write()` and
  `record_fetch_outcome()` take them; `init`/`refresh` read the
  `X-Kyvvu-Agent-Id` header and `SessionStart` the runner's
  `policy_status().agent_id`), and an envelope from before is read from the one
  agent its policies name (`PolicyCacheEnvelope.served_agent_id`). A malformed
  recorded `agent_id` is an unreadable cache. `load_from_cache()` takes a
  required `agent_id=` and reports a mismatch, or a config naming no agent, as
  unavailable with the new `UnavailableCause.agent_mismatch`: a deny under
  `enforce`, `UNCHECKED` in monitor mode, and a message naming both ids and
  the setup command (now `kyvvu claude setup`). A matching set is loaded with `served_agent_id=`, so
  the runner refuses any other `agent_id` in the hook process as well.
  `SessionStart` checks the agent its fetch was served for the same way, and
  does not mark the cache untrusted for it. `AgentBindingError` from
  `evaluate()`, `restore_task()` or anywhere else in a hook denies a
  `PreToolUse` under `enforce` (or `fail_mode: closed`) and is logged; at the
  task start it is logged (`agent_binding_refused`) and the start recorded
  unevaluated. `PreToolUse` on an uninitialised config denies under `enforce`
  as it already did under `fail_mode: closed`. The status command (now `kyvvu claude status`) prints
  `Policies for:` and flags a `MISMATCH`.

## [0.7.0] - 2026-10-17

- **Fixed:** refused as too old by the platform, kyvvu-claude says so
  consistently. `SessionStart` no longer prints the engine's "nothing can be
  enforced" line before loading a cache it then enforces; one line names the
  cached set. The status command (now `kyvvu claude status`) names the too-old cause and
  `pip install -U kyvvu-claude` for a cached set, and drops the stray
  `KYVVU: 0 policies in effect` notice. With nothing cached, `PreToolUse`
  denies with the upgrade reason instead of "no policy cache recording a
  successful fetch" (a recorded refusal no longer marks the session's cache
  untrusted; the decision is unchanged). The refresh command (now `kyvvu claude refresh`) names what the
  cache still holds.

- **Added:** a blocked registration (`PolicyStatus.registration_blocked`)
  is mapped like an unavailable policy set, with its own
  `UnavailableCause.registration_blocked`: a `PreToolUse` under `enforce` is
  denied, monitor mode logs it `UNCHECKED`, and the banner and status name the
  blocking policies.

- **Changed:** a hook `tool_use_id` outside the engine's `action_id`
  grammar (letters, digits and `. _ : -`, 1-255 characters) is mapped to `x-`
  plus 32 hex digits of its SHA-256, deterministically, so PreToolUse and
  PostToolUse still pair; a tool name used as `step_name` has control
  characters replaced and is cut to 255 characters. Neither can fail a hook.

- **Breaking:** A completed `AskUserQuestion` emits a human gate with
  `output.decision: pass`; its input is kept out of exported properties.

- **Breaking:** Recorded steps carry the per-task ordinal as `seq`, and
  the sub-agent stamp under `properties["kyvvu.subagent"]` names the parent
  spawn `spawn_seq` (was `spawn_step`). Session files written by an earlier
  version stay readable.

- **Breaking:** The behavior field is `kind` and its enum is
  `ActionKind`; the retired field and enum names are rejected. Policy kind
  parameters are `target_kinds`, `trigger_kinds`, `forbidden_kind`,
  `forbidden_kinds`, `required_kind`, `taint_kind`, and
  `forbidden_predecessor_kinds`; old parameter names are rejected. A step
  policy's `field` needs a complete path such as `input.recipient` or
  `properties.message.recipient` (that is, `input.<name>` or
  `properties.<name>`); bare data field names are rejected.

## [0.6.0] - 2026-10-01

Requires the matching `kyvvu-engine` release.

### Breaking changes

- **The environment defaults to `production` and reads `KV_ENVIRONMENT`.**
  It used to default to `development`. A value saved in the config file still
  wins.
- **An unloadable cached policy set is reported as unavailable.** The
  engine raises `PolicyLoadError` rather than dropping policies; the hooks turn
  any exception into an allow, so `policy_state.load_from_cache` catches it and
  reports the set as unavailable (`unloadable_set`), which denies under
  `enforce`. The per-policy "dropped" lines are gone from `kyvvu-claude`'s status
  output.

### Changed

- Incident reports and trace flushes are asynchronous in the engine. A hook
  is a short-lived process; it relies on the engine's `atexit` flush, which waits
  up to `KV_REPORT_EXIT_FLUSH_SECONDS` (default 2 seconds) for queued reports.

## [0.4.0] - 2026-08-27

**Breaking.** Follows `kyvvu-engine` 0.10.0 in restoring the `task.*`
action-type namespace. Requires `kyvvu-engine>=0.10.0`.

### Breaking changes

- **The four task-lifecycle step types return to the `task.*` namespace**:
  `step.task_start` → `task.start`, `step.task_end` → `task.end`,
  `step.task_error` → `task.error`, `step.task_idle` → `task.idle`. The
  `StepType` members are renamed to match, so the hook and mapper code fails at
  import against an older engine rather than silently emitting a value nothing
  matches.

  `claude-code.template.yaml` needed no change: it maps Claude Code tool events
  onto the eight behavioral `step.*` types only. The task-boundary markers are
  emitted programmatically from `hooks.py` (`SessionStart` opens a task,
  `Stop` closes it), which is where the rename lands.

- The `kyvvu-engine` dependency floor moves to `>=0.10.0,<1.0.0`. Installing
  0.4.0 against engine 0.9.0 raises `AttributeError` on the renamed members at
  import time.
