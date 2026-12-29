## Framework and harness contracts and evidence limits

Capability references were checked on 2026-12-01. Exclusions describe the
upstream's event surface, never the integration's current capture output. A
capture change, missing gate or failed replay is a required failure.

- Python calls can have zero arguments, long strings and collections. These
  are required decorator cases ([Python call semantics](https://docs.python.org/3/reference/expressions.html#calls)).
  Capture must preserve policy-visible inputs; its own truncation cannot justify exclusion.
- LangGraph can suspend before an answer and resume with `Command(resume=...)`.
  Pending and completed gates are required, including through LangChain's
  LangGraph approval runtime ([interrupt contract](https://docs.langchain.com/oss/python/langgraph/interrupts)).
  Only a token-echo approval answer with an explicit boolean decision supplies
  a pass or deny; use `approval_answer(interrupt_value, approved)`. A callback root may
  finish its suspended invocation; its task stays open, and its resumed invocation continues that task.
- LangChain callback arguments have upstream-defined envelopes (`prompts`, tool
  `input_str`/`inputs`, chain `inputs`/`outputs`), and root chains emit their
  inbound and outbound messages. Cases requiring a different callback envelope,
  or another framework's identity, cannot be replayed as that upstream's callbacks
  ([callback API](https://reference.langchain.com/python/langchain_core/callbacks/)).
- CrewAI conformance uses a real Crew, Agent and Task, a local BaseLLM and real
  tools. The public governed kickoff must raise CrewAI's `HookAborted`, with
  the engine policy error as its cause; unrelated upstream errors fail the case.
  After a block that only needs an approval, the driver raises it itself.
  Tool and provider bodies mark execution; inbound callback completion and
  the governed call's return establish message receipt and delivery. Extra upstream model
  and lifecycle events still reach the engine and may change sequence policies.
  A terminal aborted kickoff cannot continue actions in that same task. Upstream
  callbacks carry tool arguments and model messages, rather than arbitrary AAG
  input keys ([execution hooks](https://docs.crewai.com/en/learn/execution-hooks),
  [event listeners](https://docs.crewai.com/en/concepts/event-listener)).
  Gates use the hook context's native `request_human_input()`; only the
  explicit answer `approve` passes. Empty input and other feedback deny.
  A pending prompt never records a pass. Warnings remain visible Python
  warnings and allow execution ([tool approval hooks](https://docs.crewai.com/en/learn/tool-hooks)).
- Claude Code's `PreToolUse` answer controls the tool: `deny` stops it, `ask`
  requests permission, and `allow` permits it subject to upstream permissions.
  The hook catalogue has no synchronous pre-inference model event or platform
  registration event. A tool completion alone does not attest a human gate answer
  ([hook catalogue and decision contract](https://code.claude.com/docs/en/hooks#pretooluse-decision-control)).
- ACS's documented tool request decision is enforced by its upstream shim. The
  protocol has no pre-inference model hook; an independent AAG gate without its
  preceding request/answer cannot be supplied by a tool hook. Registration is
  outside its hook protocol
  ([ACS specification and reference harnesses](https://github.com/GenAI-Security-Project/agent-control-standard)).

For harness integrations, **verified** means the installed hook contract is exercised,
combined with the cited upstream contract that the hook answer is honoured.
Harness verification runs the installed hook command as a subprocess against a
separate resident sidecar or Guardian, crossing its real socket and wire parser.
A local executor follows the documented upstream contract and runs a tool subprocess
only after allow; file side effects establish whether its body ran. Clocks and
generated identities are fixed for the case. Policy evaluation, recording,
exports, hook transport and decisions are real. This verifies the integration's
hook contract; those replays alone do not claim that a real agent executable was
exercised. Claude's required A/B/C tests separately invoke its real native
executable with a local provider, as described below.

For harness integrations, **certified** additionally requires a live run with the real
agent demonstrating enforcement. Certification of Claude Code or ACS requires a successful manual
`certification-live.yml` run at the current commit, with the live enforcement
step actually executed, plus current-head owner approval. That workflow uses
`ANTHROPIC_API_KEY` when configured. An absent secret or skipped live step cannot
grant certification. Ordinary verification requires no hosted-model credential.

`STATUS.md` and package badges use the newest stable PyPI engine satisfying
each integration's declared engine requirement. If no compatible release exists,
they use the source pin and say "checked against engine <sha> (unreleased)".
Index or installation failures fail the run rather than falling back. Scheduled candidate runs
write `STATUS-PRERELEASE.md` and `CONFORMANCE-PRERELEASE.md` separately and open
regression issues. They never overwrite the authoritative badges.


### Upstreams that stop on block

A driver can declare `stops_on_block: true` in its `ConformanceEvidence`, with
`block_reference` citing the framework's documented or observed abort behavior.
For such a upstream, the suite checks execution up to and including the first
expected engine block. Every matched prefix decision must equal the fixture
expectation, including allow and warn. An unexpected block fails. The blocked
action's body must not run, its engine export must
exist, and the upstream must raise its native exception. A missing block, swallowed
exception, missing export or omitted reachable fixture action still fails.

The upstream's extra lifecycle, message and model actions remain governed and
checked. An extra upstream action that blocks fails the case; it cannot grant a
passing unreachable suffix. Only a block expected by the fixture determines the
end of the reachable prefix. Each later fixture action is
listed as **unreachable after block**, including actions in later tasks of the
case; those actions contribute no execution evidence. Terminal `task.error`
cleanup may still be exported and is checked, but cannot execute an action body
or resume the case.

CrewAI declares this capability in its replay driver. Its
[hook dispatcher](https://github.com/crewAIInc/crewAI/blob/main/lib/crewai/src/crewai/hooks/dispatch.py)
propagates `HookAborted`; the real governed kickoff must surface it with the
engine block as its cause. Kickoff boundaries, inbound messages and model calls
needed to select tools can therefore block before a fixture action. Such an
unexpected block fails conformance even when governance is preserved. Only an
expected block grants a passing prefix with an unreachable suffix. A tool call
that only needs an approval does not end the crew. The driver ends the replay
there itself, because CrewAI's extra model calls would change the later
decisions of the fixture. CrewAI's
[execution flow](https://docs.crewai.com/en/learn/execution-hooks) and
[event listener contract](https://docs.crewai.com/en/concepts/event-listener)
describe these native surfaces. The explicit gate helper uses CrewAI's console
approval mechanism; it cannot resume an aborted kickoff.

The other current drivers continue by invoking independent calls or hook
requests after a denied action; they do not declare `stops_on_block` and must
supply evidence for their complete applicable case sequences.

### CrewAI sequence applicability review (2026-12-01)

The engine fixtures are AAG sequences, not necessarily complete Crew executions.
Crew kickoff emits `task.start` and an inbound `step.message GET`; its executor
calls a model before selecting a tool. These are real governed operations, not
duplicate integration actions. The shipped template correctly maps kickoff,
message receipt and inference. CrewAI Task/Agent events only enrich metadata;
they do not add AAG task starts. No integration/template defect or universally
incorrect engine case was found in the nine unexpected-block failures.

Eight fixtures cannot retain their expected decisions inside that native
sequence (category **b**). `crew_contracts.py` records the reviewed reasons and
SHA-256 of each complete engine fixture. Applicability is decided before replay,
never inferred from a failed decision. A changed fixture fails for review; a new
fixture is replayed normally. No policy, threshold, action meaning, expected
verdict or engine case is rewritten. These cases are **not applicable**, not
passed and not unreachable-prefix successes.

`tests/test_conformance_replay.py`, required by native verification step 10,
still executes every excluded fixture through `run_native`. It checks the exact
native prefix, decisions, body execution, `HookAborted` and exporter records,
and proves the unchanged strict checker rejects that sequence against the
original fixture. Thus a capture/enforcement regression cannot gain verification
by invoking an exclusion. This evidence verifies the upstream's earlier veto; it
does not claim execution of the fixture's unreachable intended operations.

| Original failing case | Cause and category | Resolution |
| --- | --- | --- |
| `any_of/decisions.yaml` | **b**: allows only models/gates; native `task.start crew` is blocked first. | Reviewed sequence exclusion; assert kickoff veto. |
| `current_is/decisions.yaml` | **b**: allows only models; native `task.start crew` is blocked first. | Reviewed sequence exclusion; assert kickoff veto. |
| `current_is/source-unavailable-closed.yaml` | **b**: fail-closed permits the boundary but blocks `user_input` before the fixture's model. | Reviewed sequence exclusion; assert inbound veto and terminal cleanup. |
| `execution_max_steps/scenario-03-bulk-email.yaml` | **b**: the policy counts all messages, including inbound GET. After receipt and two sends, send three (`action-3`) exceeds three messages. The fixture expects send four to block. | Reviewed sequence exclusion; assert the entire prefix and third-send veto. |
| `field_in_list/decisions.yaml` | **b**: every action must be named `lookup`; kickoff is named `crew`. | Reviewed sequence exclusion; assert kickoff veto. |
| `field_matches_regex/decisions.yaml` | **b**: every action name must match `^lookup$`; kickoff is named `crew`. | Reviewed sequence exclusion; assert kickoff veto. |
| `history_contains/decisions.yaml` | Replay defect, outside the proposed integration/native/case trichotomy: selecting the first model before kickoff leaked its per-action high-risk context onto `task.start`. | Remove early selection; the native before-model hook already selects it. Kickoff uses the ordinary context; the intended high-risk model blocks. The fixture now passes with its expected terminal suffix. No integration mapping change. |
| `not/decisions.yaml` | **b**: models are forbidden, but CrewAI must call one before selecting the fixture's allowed exec tool. | Reviewed sequence exclusion; assert provider veto before tool execution. |
| `step_name_in_allowlist/decisions.yaml` | **b**: allowlist contains only `lookup`; native kickoff is named `crew`. | Reviewed sequence exclusion; assert kickoff veto. |

Investigation log: synchronized all workspace packages/extras; read the factory,
mapper/template, driver, checker and pinned cases; recorded real native traces
for all nine; reproduced the context leak with a failing test before removing
early selection; reproduced missing applicability handling and fixture-change
protection with failing tests before adding the reviewed contracts; retained
strict rejection tests and added exact native-prefix/export assertions; made
those replay tests mandatory native evidence. Engine source cases and the
strict conformance checker remain unchanged. The requested crapper, dryer and
mutator tools were not available in the tool catalogue or executable search.

Validation: CrewAI package tests **96 passed**, stub tests **104 passed**, shared
integration-suite tests **56 passed**; Ruff and strict mypy passed for both
packages. The complete status command exercised all six integrations. Its first
run verified CrewAI but encountered a Claude Code sidecar startup failure;
the isolated failing test passed with a dedicated writable `XDG_RUNTIME_DIR`.
The status command was rerun with that runtime directory. Test/runtime data used
`/tmp`; no engine fixtures or integration implementation files were changed,
and all worktree changes were left uncommitted for the operator.

### Native approval scope and recovered denial

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
A governed call uses the model's tool-call ID when present, otherwise the
LangChain run ID. Child runnables share approval occurrence counters within
their node execution, including when a parent invokes the same child again.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. LangGraph checkpoints a unique request
occurrence, so identical questions in different branches accept different answers.

LangChain and LangGraph retain a hard block through runnable fallback or
`ToolNode(handle_tool_errors=True)` recovery: root completion records
`task.error` and raises the original block. The handler also exposes
`is_blocked` and `blocked_exception`. CrewAI's direct `crew.kickoff()` collects
completion-listener exceptions and may return a blocked answer, but Kyvvu still
records `task.error`; `listener.kickoff()` withholds that answer and raises
`HookAborted`. The decorator retains a caught hard block: successful closure emits `task.error`
and raises the original denial.
A block that only needs a passed human gate is not a hard block: the decorator, LangChain
and LangGraph do not retain it. For a tool call, CrewAI does not retain it either, and
Pydantic AI turns it into a native approval request.

Named binding fixtures use the public split-phase gate API (`start_gate` with
`properties.approves`, then `finish_gate`) around actual LangGraph interrupts
or CrewAI human-input hooks. This preserves a fixture's deliberately named or
unbound gate independently of its next operation. The convenience native
`approval()` APIs bind their next captured call; required step 15 separately
exercises those APIs with identical requests, replay and parallel branches.
The fixture expectations and conformance checker are unchanged.


### Claude Code final input and native approval review (2026-12-02)

Reviewed installed native Claude Code **2.1.333** at
`~/.local/share/claude/versions/2.1.333`, SHA-256
`d8b4eb85b7df544a72d690779048ec5eff60c1475f00cdd4f73d0c473634967b`,
and the [hooks reference](https://code.claude.com/docs/en/hooks) snapshot on
2026-12-02. The executable contains its bundled JavaScript; byte offsets below
identify observations in this exact binary, not a supported public API.

| Contract question | Finding and evidence |
| --- | --- |
| Ordering | Matching settings hooks run concurrently, not in configuration order ([configuration](https://code.claude.com/docs/en/hooks#configuration)). Bundled `x_i` constructs one original `tool_input` for settings dispatch (`Lje` at byte 354044519). An array position is not a last-hook privilege. |
| Conflicting updates | `updatedInput` replaces the whole object ([PreToolUse decision control](https://code.claude.com/docs/en/hooks#pretooluse-decision-control)). Bundled `Jce` at byte 349793404 combines results with later defined fields overwriting earlier ones; the dispatch consumer at byte 354240111 validates and yields successive input replacements. Conflicts do not automatically deny. Which result is consumed last is not a documented stable registration-order guarantee. |
| Decisions | `deny` dominates other permission decisions ([decision precedence](https://code.claude.com/docs/en/hooks#pretooluse-decision-control)); it does not reserve the arguments for one hook. Real-upstream A originally allowed SAFE and executed a foreign FORBIDDEN replacement. |
| Final input visibility or locking | Ordinary command hooks receive the original settings-dispatch input; there is no documented final merged-input command event, last-handler guarantee, or output field that locks input. Bundled dispatch consumes replacements after settings-hook invocation. Returning our evaluated input cannot safely select it as the winner. |
| Other events | [PermissionRequest](https://code.claude.com/docs/en/hooks#permissionrequest) can see a permission request before execution, but is conditional, can auto-allow and can replace input. [PostToolUse](https://code.claude.com/docs/en/hooks#posttooluse) includes input after success, too late to prevent execution. PostToolUseFailure is also after the attempt. Neither is a final pre-execution checkpoint. |

Chosen fix: preference **3**, refuse unverifiable configurations rather than
claiming a final-input checkpoint or winning `updatedInput`. Under enforcement,
every discovered foreign PreToolUse or PermissionRequest handler denies the
call before execution when its matcher can match the current tool, regardless
of policy allow or handler type. Unparseable matchers count as matching.
Unreadable settings also deny. Recheck every delivery; recognize only the current installed
console executable by file identity. Uninstall's basename recognizer is not a
trust check; a foreign executable with the same filename also denies. Discovery has the same
user/project/repository/main-checkout/managed/plugin scope as native permission
inspection, including enabled/applicable plugins and skill/subagent frontmatter.
Session --settings, unregistered --plugin-dir plugins and server/MDM/registry
managed settings are unsupported. It cannot attest invisible programmatic hooks or mods, nor lock
out concurrent settings changes. These are unsupported enforcement configurations,
explicitly documented in the package; trusted stable configuration is required.

A acceptance still checks the original SAFE input and absence of the FORBIDDEN
side effect. It now requires an explicit unverifiable denial, tests the mutator
on either side of Kyvvu's configuration entry, and includes an independent SAFE
execution control. It does not remove the mutation or treat replay as execution.

B acceptance uses the real executable's streaming permission-control protocol
with a synthetic permission client and local Messages provider. A native ask is
allowed for one call; after its completion annotation is recorded, two sibling
calls both ask again under `step_requires_gate` with `bind: action`. The client
denies both. All three original intents remain blocked in the engine trace,
all three annotations have kind `agent_native_unverified` and no decision, and
only the first tool body executes. No authenticated Kyvvu approval helper exists
in this package, so it emits no passed human approval or `approves` assertion.
This proves conservative native handling, not human authentication. See the
[permission decision contract](https://code.claude.com/docs/en/hooks#pretooluse-decision-control).

Action log and validation evidence are maintained with the task's external run
artifacts. No engine fixtures, strict checker, A/B/C requirements or expected
policy verdicts were changed.
