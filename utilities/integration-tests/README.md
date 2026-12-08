# Shared integration contract

Install `kyvvu-integration-tests` through an integration's `test` extra. Import
`IntegrationTests` from `kyvvu_integration_tests.suite` and subclass it in a
collected test module. Supply `package`, `replay`, `config`, and `register` as
shown by the six reference integrations' `tests/test_factory_contract.py`.
The factory README defines the evidence schema, capture process and test steps.
Run `pytest tests/test_factory_contract.py -v -rxX` to see each step's result.
The package has no dependency on or import of kyvvu-cli.

The package also provides the factory catalogue importer and format-2 rule
proposer as Python module commands. See [the factory guide](../README.md) for
input formats, review steps and the full coding-agent instructions.

Run the complete status path with:

```sh
uv run --no-sync python -m kyvvu_integration_tests.status
```

The runner loads `TestIntegration` from `tests/test_factory_contract.py` and adds
`VerificationTests`. Tests run in separate package processes so upstream globals,
fixtures and engine state are isolated. Missing contract classes or acceptance
evidence remain contributed; assertions and skipped tests name the failing step.
Normal package checks still have to pass in CI. The status command returns a
failure for misplaced packages or certification without verification, while
incomplete verification itself is allowed for contributions.

`tests/verification.yaml` selects native tests, relative to the package root:

```yaml
hook_modules: [hook_entry]  # harness kind only; all transitive local imports are checked
steps:
  5: [tests/test_policy_modes.py]
  8: [tests/test_trace_export.py]
  9: [tests/test_hook_forwarding.py]  # harness kind only
  10: [tests/test_native_decisions.py]
  11: [tests/test_task_isolation.py]
  12: [tests/test_sidecar_failure.py] # harness kind only
  13: [tests/test_standalone_command.py] # harness kind only
  14: [tests/test_final_arguments.py]
  15: [tests/test_bound_approval.py]
  16: [tests/test_recovered_block.py]
  17: [tests/test_oversized_events.py]
```

Every selected test must run and pass. The tests must prove the whole named
step, including both policy modes, gates and warnings, repeat setup/uninstall,
concurrent task isolation or bounded open/closed failure as applicable. A smoke
test does not provide acceptance evidence. The suite also statically rejects
HTTP clients and platform endpoints, framework processes/sockets/serve extras,
and engine construction or task state in transitive hook modules. AF_UNIX HTTP
framing to an agent's own sidecar is permitted.

For step 4, add `conformance = staticmethod(replay_case)` to `TestIntegration`.
The callable receives each policy YAML case path from the engine source pin and
returns `ConformanceEvidence` from `kyvvu_integration_tests.conformance`. It must
drive real framework execution or the actual agent hook protocol, with a real
engine. Supply one `Observation` per action or registration, in case order:
`intended` is the actual AAG sequence received by the engine (including recorded
completion fields), `decision` its actual decision, and `body_executed` whether
the upstream executed the action. `exported` contains flattened engine exporter
records; `platform_callers` contains the qualified modules observed at the
platform transport boundary. Preserve the case's task, action IDs, clock,
context, pending operations and end-task boundaries. Instrument engine input
and exporters; never substitute expected decisions or replay only the engine's
standalone evaluator. Blocks must prevent the body from running. The suite
checks every reachable case action and its exporter record (see the terminal-block
rule below), and rejects platform calls
outside `kyvvu_engine`.

The pinned engine checkout is resolved from uv's Git cache and its commit is
verified. `KYVVU_ENGINE_SOURCE` can specify an explicit checkout of the exact
root pin. An unavailable source is a step 4 failure, never a silent skip.
`conformance/__init__.py` also exposes that source's AAG and trace test helpers
for the repository's existing tests.

Statuses are generated facts. A complete framework path has steps 1–11; an
harness path has steps 1–13. Both kinds additionally require steps 14–17
(final arguments, action-bound approval, hard-block recovery and oversized events). Missing or failing steps yield contributed. Passing
all steps yields verified, or certified if the protected metadata flag is true.
The certification approval workflow checks changes against the trusted base's
Kyvvu owner list and requires approval of the latest PR head. Claude Code and
ACS additionally require the manually dispatched live-agent workflow to have
actually executed its enforcement step at that head. It needs the configured
`ANTHROPIC_API_KEY` secret; missing credentials never grant certification.

Published status selects the newest stable PyPI engine satisfying each
integration's engine requirement. If no compatible release exists, the runner
uses the source pin and labels it "checked against engine <sha> (unreleased)".
Index and installation errors fail explicitly. Scheduled runs publish results
through one maintained pull request. Those results govern package badges. Candidate results are published
separately as `STATUS-PRERELEASE.md` and `CONFORMANCE-PRERELEASE.md`, and open
deduplicated regression issues. Enable GitHub Actions pull-request creation in
the repository settings. Pull requests created with `GITHUB_TOKEN` do not trigger
ordinary pull-request workflows automatically; follow the repository's review
and check procedure before merging.

Scheduled runs use `--allow-certification-loss` so an existing certified flag
can lose its displayed status and open a regression issue. Pull requests and
`make check` use the default strict check, which refuses a certified flag while
verification fails. The flag itself remains protected metadata.


The six reference packages provide real upstream drivers in `host_conformance.py`.
Decorator cases execute decorated functions, including suspended async calls;
LangChain invokes real chain and tool/model runs; LangGraph runs local tools
and models inside compiled graphs. Lifecycle messages are observed at root
body entry and successful upstream return; pending tools stay inside their actual
bodies until the evidence snapshot. Both use real callback dispatch; CrewAI runs real Crew/Agent/Task execution with a scripted
provider and real tools, preserving CrewAI’s native `HookAborted` at the governed kickoff boundary. Gates use CrewAI’s native hook prompt, with only explicit approval recording a pass. Claude
and ACS execute installed hook commands in subprocesses against separate
resident server processes. A local upstream-contract executor invokes a tool
subprocess only after allow and observes its file side effect. Clocks and generated identities are fixed
at capture, never at the engine's evaluation boundary. Scenario templates
supply the arbitrary case meanings through the supported template API; the
capture contract separately checks every shipped mapping rule.

`CONFORMANCE.md` is generated alongside `STATUS.md`. It lists every pinned
case for every integration, including explicit not-applicable reasons. The
runner continues after failures, refuses verification if any applicable case
fails, and refuses an entirely not-applicable suite. Engine wire task boundaries
intentionally omit per-action identities; all captured case fields are checked
unchanged.

Exclusions describe upstream surfaces: registration is not an agent hook, callback
input envelopes differ, and some recorded traces identify a different upstream.
A driver whose upstream terminates execution on a block declares `stops_on_block=True`
and a `block_reference` citation in `ConformanceEvidence`. The suite checks all
observed actions through the first expected engine block. Every matched prefix
decision must equal the fixture expectation. An unexpected block, including
one on an extra native upstream event, fails rather than truncating a passing case. The
blocked body must not run, its export must exist, and its `Observation` must
record the observed `native_exception`. Later fixture actions are listed as
"unreachable after block" in the report and provide no execution evidence.
Missing reachable actions or an unobserved block still fail. CrewAI uses this
rule with its propagated `HookAborted`; other current drivers invoke separate
calls or requests after a block and require the complete sequence. Pending LangGraph approvals and empty or large Python
inputs are required cases. Claude's model transcript is retrospective and its permission hook
does not attest a human gate pass. Every exclusion appears in the report.

Framework approval evidence uses a checkpointed LangGraph interrupt/resume
runtime, a local model and a real tool. The handlers' `approval(question)`
method grants a completed human gate only after the runtime returns an explicit
token-echo resume answer from `approval_answer(interrupt_value, approved)`. Initial interruption, pass, denial, warnings and the
exception raised by a denied tool call are exercised. For LangChain, install
`kyvvu-langchain[approval]`; LangGraph already supplies this runtime.

ACS currently remains contributed: it provides a resident Guardian endpoint,
with an installed stateless hook shim, but no reversible upstream installation. Its setup stores
credentials, and there is no client-hook uninstall or configurable client-side unreachable
fail-mode acceptance evidence. Wire-server error handling cannot stand in for
those missing agent-side behaviors. The suite reports these failures rather
than granting verification from Guardian-only tests. A concrete ACS client
shim, reversible upstream hook installation and forwarding into kyvvu-serve are
needed to meet the harness path.

Signed CLA enforcement remains a separate follow-up.

CrewAI's reviewed sequence exclusions live in `crew_contracts.py`, pinned to
complete fixture contents. They describe native kickoff/message/model events
that make the original fixture sequence impossible; changed fixtures require
review. They never turn an unexpected block into a pass. Required native tests
still replay each excluded fixture and verify its exact earlier veto, body
suppression and engine exports. See the generated `CONFORMANCE.md` CrewAI
sequence applicability review for the per-case investigation and driver-context
fix. New cases receive the strict checker without a default exclusion.

[Documentation](https://docs.kyvvu.com/)

Required enforcement evidence includes interactions: A+D transforms a safe argument into
1 MiB of padding followed by a forbidden suffix; A+B transforms an approved argument
harmlessly under `bind: action` and `max_steps_since_gate: 1`. The first must deny without
running the body; the second must execute once with the final arguments and one recorded
action. LangChain and LangGraph select these cases in both relevant verification steps.
Decorator, CrewAI and Pydantic AI also select oversized final-argument transformations in A and D.
