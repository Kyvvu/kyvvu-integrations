# Changelog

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
