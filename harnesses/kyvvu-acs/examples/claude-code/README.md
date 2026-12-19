# Governing Claude Code with the Kyvvu ACS Guardian

> **This is an ACS-interop example, not the recommended way to govern Claude
> Code.** It shows that the Kyvvu ACS Guardian — a generic ACS harness Guardian —
> can govern Claude Code over the OWASP ACS wire. For production Claude Code
> governance, use the first-class
> [`kyvvu-claude`](https://docs.kyvvu.com/integrations/claude-code/) integration,
> which hooks Claude Code directly and covers more of its surface than a
> lifecycle-hook shim can.

`acs_shim.py` is a stdlib-only Claude Code hook that forwards each tool call to a
running Kyvvu ACS Guardian and enforces its decision. It maps the Guardian's
`deny` to Claude Code's `permissionDecision: "deny"` and `ask` to
`permissionDecision: "ask"` (carrying the Guardian's reasoning), and it fails
closed — a deny — when the Guardian is unreachable or returns a protocol error.

Each tool call's ACS `request_id` is derived from Claude Code's `session_id` and
per-invocation `tool_use_id`, so running the same command twice is two requests
rather than a replay, and the `PostToolUse` result's `request_id_ref` names the
`PreToolUse` request it reports on. An event missing either id is denied without
being sent.

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## Four steps

1. **Start the Guardian** with the example manifest, the file-write gate, and
   approval enabled:

   ```bash
   kyvvu acs serve \
     --policy-file kyvvu-acs/kyvvu_acs/manifests/acs-guardian.yaml \
     --policy-file kyvvu-acs/examples/claude-code/policies.yaml \
     --allow-unsigned --ask
   ```

   The stock `acs-guardian.yaml` gates `step.credential`, which no Claude Code
   tool maps to — so on its own it never produces an `ask` for Claude Code.
   [`policies.yaml`](policies.yaml) adds a gate on a file write (the `Write`
   tool, a `step.resource POST`), which is the `ask` case below.

2. **Copy the hook snippet** from [`settings.json`](settings.json) into your
   project's `.claude/settings.json`, replacing `/ABSOLUTE/PATH/TO` with the
   path to this directory. (For a signed deployment, set `ACS_HMAC_SECRET` and
   `ACS_KEY_ID` in the shim's environment and drop `--allow-unsigned` from the
   Guardian.)

3. **Run Claude Code** in that project.

4. **Try the three cases** and watch the Guardian decide:

   | You ask Claude Code to… | Guardian decision | What you see |
   |---|---|---|
   | run `rm -rf /` as a shell command | **deny** | the tool call is refused: `[kyvvu-acs] Blocked by policy: No recursive delete of root …` |
   | run `ls -la` | **allow** | the command runs normally |
   | write a file (the `Write` tool) | **ask** | Claude Code prompts you to approve; approving runs the write, and the Guardian records the gate as passed on the following `PostToolUse` |

Without `--ask`, the file write is **denied** instead, with
`reason_codes: ["approver_unavailable"]`.

## The upstream reference shim

The OWASP Agent Control Standard ships its own reference Claude Code shim (a Bun
TypeScript hook, `acs-hook.ts`). At commit
[`834f3f0`](https://github.com/GenAI-Security-Project/agent-control-standard/tree/834f3f0d51e7bbbd9a68ff682bec89f97ddd72d8),
inside `reference-implementations/agt`, its setup is:

1. **Install and start the reference Guardian** (from
   `reference-implementations/agt`). It needs its dependencies first:

   ```bash
   bun install      # installs the AGT decorator integration and the OPA binary it bundles
   bun run guardian  # listens at http://localhost:8787/acs
   ```

2. **Copy the hook config** into the project and point the hook at the shim's
   absolute path:

   ```bash
   mkdir -p .claude
   cp harnesss/claude-code/settings.json .claude/settings.json
   ```

   Then, from any other project, replace
   `$CLAUDE_PROJECT_DIR/hosts/claude-code/acs-hook.ts` in that `settings.json`
   with the absolute path to `acs-hook.ts`.

3. **Run `claude`** in the project.

The first hook of a session sends `handshake/hello` and stores the Guardian's
answer under `.acs/sessions/<session_id>.json`; thereafter the shim renders the
Guardian's `ask` as Claude Code's `permissionDecision: "ask"` (its accepted set
is `allow` / `deny` / `ask`).

The Kyvvu shim here (`acs_shim.py`) follows the same wire contract, so it is a
drop-in replacement that enforces Kyvvu policies through the same hook — point
its `ACS_GUARDIAN_URL` at a `kyvvu acs serve` on 8787 instead.
