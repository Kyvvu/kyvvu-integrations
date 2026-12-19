<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 Kyvvu B.V. -->

# `kyvvu_acs.acs` — the ACS wire layer

A self-contained reference **Guardian** for the OWASP Agent Control Standard
(ACS). It speaks the ACS JSON-RPC protocol over `POST /acs`: validates the
envelope, verifies the HMAC signature, checks replay and clock skew, maintains
the per-session audit chain, and renders a signed decision response. It decides
nothing itself — it calls a [`Decider`](decider.py) and renders what comes
back.

## Liftable upstream

This package is intended to be lifted out and published as a standalone Python
reference Guardian with no Kyvvu dependency. To keep that true, **everything
here imports only**:

- the Python standard library,
- `jsonschema` (envelope/payload validation) and `referencing` (`$ref`s),
- `rfc8785` (JCS canonicalisation, via `canonical.py`),
- `fastapi` / `starlette` (the server),
- its own siblings (`kyvvu_acs.acs.*`), including the boundary types in
  `kyvvu_acs.acs.decider` (`Hook`, `AcsDecision`, `AskDetails`, `Decider`) and
  the wire-only config in `kyvvu_acs.acs.config` (`WireConfig`).

It **never** imports `kyvvu_engine`, `kyvvu_templates`, `kyvvu_acs.mapping`,
`kyvvu_acs.guardian` or `kyvvu_acs.settings`. A test
(`tests/test_import_guard.py`) asserts that importing every `kyvvu_acs.acs`
module pulls in no other `kyvvu_acs` or `kyvvu_*` module.

## Modules

| Module | Responsibility |
|---|---|
| `schemas.py` | Load the vendored ACS schemas (via `importlib.resources`, works from a wheel); `validate(method, envelope)`. |
| `envelope.py` | `Request`/`Response` framing and the JSON-RPC + ACS error registry. |
| `canonical.py` | RFC 8785 (JCS) canonicalisation. |
| `signature.py` | HMAC-SHA256 over `JCS(envelope \ signature)`; per-session HKDF key. |
| `replay.py` | Per-session `request_id`/`nonce` dedup and a timestamp skew window. |
| `chain.py` | The ACS audit chain (`entry_hash`, rolling `chain_hash`). Separate from the engine's chain. |
| `handshake.py` | ClientHello → ServerHello; `methods_evaluated` intersection. |
| `hooks.py` | The 19 `steps/*` methods as a data table (decision-eligibility, lifecycle). |
| `config.py` | `WireConfig`: the wire-only settings (no Kyvvu policy fields). |
| `decider.py` | The boundary types: `Hook`, `AcsDecision`, `AskDetails`, `Decider`. |
| `envelope_log.py` | Append-only `.acs/envelopes.jsonl` and `.acs/session-context.jsonl`. |
| `server.py` | The FastAPI app: `POST /acs`, `GET /health`; `create_app(decider, config)`. |

## What a harness must do on the wire

### Signing an envelope (HMAC baseline, §10)

1. Build the request envelope without a `signature` field.
2. Canonicalise it with JCS (RFC 8785): `canonical = JCS(envelope \ signature)`.
3. Derive the per-session key with HKDF-SHA256, **no salt** (32 zero bytes),
   `info` = the `session_id` UTF-8 bytes, length 32:
   `key = HKDF-SHA256(salt=0×32, ikm=secret, info=session_id, L=32)`.
4. `mac = HMAC-SHA256(key, canonical)`; set
   `params.signature = {algorithm: "HMAC-SHA256", value: base64(mac), key_id}`.

The §10 worked vector, pinned as a test (`tests/test_signature.py`):

- secret = the 32 bytes `00 01 … 1f`;
- `session_id = "6b1f2c9e-4d7a-4e3b-8a51-9c0d2e7f1a36"`;
- derived key = `80f0dc8c611279bfc2af2d5f374c5cb685888192ce1af5c3e0673d8fa748e8a4`. <!-- gitleaks:allow (public §10 test vector, pinned in tests/test_signature.py) -->

### Replay and freshness

Each request carries a fresh `request_id` (and MAY carry a `nonce`); the Guardian
refuses a repeat within the session (`REPLAY_DETECTED`), and a `timestamp`
further than the skew window from its clock (`TIMESTAMP_OUT_OF_WINDOW`).

### Response signing and `chain_hash`

When the request was signed, the Guardian signs the response the same way (over
`JCS(response \ signature)` with the same per-session key) and includes the
rolling audit-chain head `chain_hash` on every content-bearing step. A harness
SHOULD verify the response signature and recompute the `chain_hash` sequence to
detect a chain rewritten after the fact.

### The `ask` substitution (§9.2)

Whether the harness can resolve an `ask` is deployment configuration (`--ask`,
`WireConfig.approver_capable`). When it is off and the Guardian would `ask`, the
wire layer substitutes `deny` with `reason_codes: ["approver_unavailable"]` and
a reasoning naming the missing capability, and records the substitution in
`.acs/envelopes.jsonl`. When it is on, the ServerHello advertises
`approver_types_supported: ["human"]`.

## Protocol errors vs. decisions

The four §17.1 protocol errors — `SIGNATURE_INVALID` (-32004),
`REPLAY_DETECTED` (-32005), `TIMESTAMP_OUT_OF_WINDOW` (-32006) and
`CHAIN_MISMATCH` (-32007), along with `SESSION_REFUSED` (-32000) and the other
registry errors — are returned as JSON-RPC **errors**, regardless of the
`--on-decision-failure` posture (spec §10.3 / §17.1). They are failures of the
protocol, not verdicts on an action, so the client's `on_decision_failure`
handler decides what to do with them. An invalid envelope is one of them: a
`steps/*` or `handshake/hello` request that fails its schema is refused with
`INVALID_REQUEST` (-32600) and never decided, as the ACS-Core suite requires.
The order is: the envelope's own shape, then the signature, then the payload.
A request changed after signing is therefore `SIGNATURE_INVALID` whatever the
change did to its payload. An error response
is signed like a result when the request names a `key_id` this Guardian holds
(§10); only `system/ping` is exempt. Every response — error or result — is
appended to `.acs/envelopes.jsonl`.

## Two chains

The chain in `chain.py` is the **ACS SessionContext** chain (spec §8.2), kept
entirely separate from the engine→platform `chain_entry_hash`. Neither is
derived from the other.
