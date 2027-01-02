# Changelog

## [Unreleased]

- **Fixed:** after `sessionEnd`, or after an hour without activity, the Guardian allowed every call of the session without
  checking it. It now denies them with `reason_codes: ["kyvvu_task_closed"]`, and the harness has to start a new session.
  A second end event is still allowed.

## [1.1.1] - 2026-12-30

1.1.0 was not published to PyPI; its entries below apply to this release.

- **Fixed:** the README says to install `httpx` for the mock harness and `httpx` and `httpx2` for the offline example.
- **Fixed:** the links in the README work on PyPI.

## [1.1.0] - 2026-12-29

- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- The vendored ACS schemas follow ACS release 0.1.6 (spec v0.1.0, commit `8eae5e3`). Compared with release 0.1.4 only `sessionEnd` changes on the wire: its `summary` may carry `decision_failures`, a count per failure class, which kyvvu-acs accepts.
- New tests: a `sessionEnd` with `summary.decision_failures` gets a valid decision, and a `toolCallResult` whose `request_id_ref` names no earlier `toolCallRequest` is recorded with the reference kept in the step's input (ACS `hooks.md`, `toolCallResult`).
- **Breaking:** a read from an MCP server has `target.trust: external`, as in kyvvu-claude and kyvvu-hermes. An egress policy
  that allows a list of domains then blocks these reads, because they have no host. `acs-guardian.yaml` 1.1.0 allows them;
  add the same condition on `target.resource_type: mcp` to your own copy.
- **Added:** a command that reads a secret file has `data.classification: secret`, and a command that writes a file has the
  file in `target.host`, unless the command holds a web address.
- **Changed:** the two Guardian manifests also see a recursive delete on a second line of a command.
- **Breaking for a custom template:** the context keys that only helped to write the expressions are gone, such as
  `secret_path_pattern`, `command_words` and `mcp_words`. A template that uses them needs `secret_files`, `classification` or `write_target` instead.

## [1.0.3] - 2026-12-23

Changes that make kyvvu-acs pass the ACS-Core conformance suite in the ACS repository (`adapters/tests/conformance/`).

- A request is checked in the order envelope shape, signature, payload. An invalid envelope or payload is refused with `INVALID_REQUEST` (-32600) and is no longer answered with a `deny`. A request changed after signing is `SIGNATURE_INVALID` whatever the change did to its payload.
- `handshake/hello` is signed like any other request; only `system/ping` is exempt. A ClientHello with a required field missing is `INVALID_REQUEST`.
- An error response is signed when the request names a `key_id` this Guardian holds.
- `system/ping` answers with `server_timestamp` next to `status` and `echo`.
- The `entry_id` of a chain entry is the request id, so an observer can recompute the chain from the requests alone.
- New stand-alone manifest `acs-example-guardian.yaml` with the four refusals of ACS's example Guardian that the suite checks. It is not loaded by default.
- The behavior template records a subagent's `intent_derivation` on its `task.start`.

## [1.0.2] - 2026-12-14

- Release 2.0, rebuilt with the engine 2.0.2 release. 1.0.1 was a release candidate and was never published.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.
- Move `agents/` packages to `harnesses/`, replace integration kind and display key `agent` with `harness`, and use `kyvvu_engine.harness_decision` instead of `agent_decision`. Distribution names and release tags stay unchanged.

- Move the complete event mapping into the behavior template using template format 2. Capture and decisions retain their existing behavior; legacy user templates retain their derived context.

- Define the stable command exit codes 0–5 locally and use named constants for existing command errors.
- Add integration metadata, the standard documentation and skill placeholders, and an offline example using the packaged manifest.
- Move the bundled behavior template into `templates/`, preserving template discovery names.
- Use the shared engine decision rule. Warnings continue with ACS warning details; gate-only blocks request native approval when the harness supports it.

- Integrations install and run independently of the CLI. Use `kyvvu-claude` or `kyvvu-acs`; the CLI plugins remain available when installed together.

## [1.0.1] - 2026-11-30

- Package the Guardian example in manifests/; platform mode never loads it and requires a live or cached policy set.

- Allow CLI 2.0 after the engine launcher moves to `kyvvu-serve`.

All notable changes to `kyvvu-acs` are documented in this file.

---

## [1.0.0] - 2026-11-04

Initial release. A Kyvvu Guardian for the OWASP Agent Control Standard (ACS),
released alongside `kyvvu-engine` 1.0.0.

- **Added:** the ACS Guardian, started with `kyvvu acs serve`. It runs a local
  FastAPI app serving one JSON-RPC endpoint (`POST /acs`) and a `GET /health`
  probe, registered through the `kyvvu.cli_plugins` protocol. One Guardian
  governs one agent out of process: the harness emits ACS hooks and the Guardian
  decides each action before it runs.
- **Added:** support for ACS spec version 0.1.0, pinned to ACS release 0.1.4.
  The vendored JSON schemas are validated against their recorded SHA-256 pins
  (`schema_data/pin.json`).
- **Added:** a three-layer architecture — the engine-free ACS wire layer
  (`kyvvu_acs/acs/`), the pure mapping layer (`kyvvu_acs/mapping/`) and the
  Guardian (`kyvvu_acs/guardian.py`) — with the boundary a parsed `Hook` and an
  `AcsDecision` so each layer is tested without the others.
- **Added:** the hook mapper and bundled `acs.template.yaml`, registered through
  the `kyvvu.templates` entry point. It maps 15 of the 19 ACS lifecycle hook
  methods to an AAG behavior and deliberately ignores 4 (`turnStart`/`turnEnd`,
  `preCompact`/`postCompact`); an unrecognised tool call maps to `step.unknown`,
  and a `--template` overlay reclassifies it without a release.
- **Added:** envelope security — HMAC signature verification over JCS
  (RFC 8785) canonicalisation with key rotation (`KV_ACS_HMAC_SECRETS`), replay
  rejection, and a per-session ACS SessionContext hash chain (spec §8.2), kept
  independent of the Kyvvu engine → platform hash chain.
- **Added:** the example `acs-guardian.yaml` policy set, enforced by `allow` /
  `warn` / `block`, with a human-approval gate surfaced as ACS `ask` under
  `--ask` (and substituted with `deny` / `approver_unavailable` without it, §9.2).
  The Guardian never returns `modify` or `defer`, and fails closed
  (`--on-decision-failure deny`) by default.
- **Added:** three policy sources mirroring `kyvvu serve` — a local manifest
  (`--policy-file`), the bundled baseline (`--baseline`), or the platform
  (`--api-url` / `--api-key` / `--agent-key`). With no source named the command
  exits with a three-option message.
- **Added:** a stdlib mock harness (`harness/mock_harness.py`) and a Claude Code
  shim example (`examples/claude-code/`).

- **Added:** requires `kyvvu-engine>=1.0.0,<2.0.0`,
  `kyvvu-templates>=1.0.0,<2.0.0`, `kyvvu-cli>=1.0.0,<2.0.0`, and Python 3.11 or
  newer.
