# Changelog

## [Unreleased]

- **Changed:** `example.yaml` is now the same file in every integration, with six policies. Deleting and running code
  need an approval, nothing is sent after reading personal data, and more than 25 tool or model calls in a task
  and an unclassified step give a warning.
- **Changed:** code tools are recorded as `step.exec` with their `command`, a tool that runs a SQL query records the
  verb of its statement, and every other tool is recorded as `step.resource` with the verb of its name.
- **Breaking:** a tool that works on a file is recorded with `target.resource_type: file` and the path in `target.host`, and
  a tool that opens a web address with `target.resource_type: url`, `target.trust: external` and the address in
  `target.host`. Both had `target.resource_type: tool`. The template finds them by the names of the arguments.
- **Changed:** a step on a secret file, such as `.env`, has `data.classification: secret`. A shell command that writes a file
  has the file in `target.host`.
- **Changed:** the command of a code or shell tool is found by the name of its argument, so a second argument that is text no
  longer ends up in `properties.command`.

## [2.0.0] - Unreleased

- Standardize public terminology on behavior and decorator integration; CLI plugin kinds are `framework` and `harness` (replacing `library` and `host`). This is a clean 2.0 break without aliases.
- `KyvvuCapability()` starts without an API key and without a manifest. It uses `KV_POLICY_FILE`,
  or else the example manifest of this package, and says so in the log.
- Rename the example manifest from `offline.yaml` to `example.yaml`.


## 0.1.0

- Add a Pydantic AI 2.77 capability with isolated tasks, template-based capture,
  preflight enforcement and completion/error recording.
- Support native deferred tool approvals and visible engine warnings.
- Include reviewed event evidence, an offline manifest, examples and factory tests.
- Authorize final model/tool dispatch after mutation hooks, retain hard denials
  across host recovery, and bind native approval gates to their following call.
- Document bounded per-call gate policies and caller-owned approval provenance.
- Add native policy-source and exported-trace evidence; use the engine's canonical
  platform agent identity. Full policy conformance remains unverified.
- Reject tool identity swaps and failed dispatch mapping; bound oversized model
  capture with truncation markers and preserve authorized actions on completion.
- Exercise capability-owned policy selection and denied-trace evaluation metadata.
- Preserve policy-relevant request metadata when bounding large message content;
  report truncated field paths and reject metadata that cannot fit.
- Reject native FallbackModel dispatch before any provider attempt; its internal
  attempts cannot be individually authorized at the current guard boundary.
- Retain all engine evaluation exceptions across recovery, and record rejected
  startup attempts with a terminal error before closing the task.
- Clarify the trusted application boundary: toolset dispatch is governed, but
  deliberate application substitution of the executable tool is outside scope.
