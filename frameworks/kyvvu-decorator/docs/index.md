# Decorator

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Decorates Python functions with explicit action annotations. The function body runs only after the engine allows the intended action.

## Install

```bash
pip install kyvvu
```

Without an API key, Kyvvu runs locally. For platform registration, construct `Kyvvu(api_key=..., framework="decorator")` and call `register_agent(name=...)`. The API key is the only credential. The URL defaults to `https://platform.kyvvu.com`; a stable machine/user agent key is derived and can be overridden with `agent_key=`. Registration uses PlatformClient.register_agent with `metadata.integration` and assigns no manifest. Register before executing framework callbacks.

## Example

From this integration's source directory after installing its test extras:

```bash
python examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `read_payroll` before its body runs. Only the allowed operation appears in the returned execution list.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| task.start | `task_start` → task.start | Captured |
| task.end | `task_end` → task.end | Captured |
| task.error | `task_error` → task.error | Captured |
| task.idle | `task_idle` → task.idle | Captured |
| step.model | `model_call` → step.model | Captured |
| step.resource | `resource_read` → step.resource GET; `resource_create` → step.resource POST; `resource_patch` → step.resource PATCH; `resource_delete` → step.resource DELETE | Captured |
| step.message | `message_send` → step.message POST; `message_read` → step.message GET | Captured |
| step.credential | `credential_read` → step.credential GET; `credential_issue` → step.credential POST; `credential_rotate` → step.credential PATCH; `credential_revoke` → step.credential DELETE | Captured |
| step.gate | `gate_check` → step.gate | Captured |
| step.self | `self_read` → step.self GET; `self_write` → step.self POST; `self_patch` → step.self PATCH; `self_delete` → step.self DELETE | Captured |
| step.exec | `exec_run` → step.exec | Captured |
| step.unknown | `unknown` → step.unknown | Captured |

Catalogue sources:
- [Kyvvu decorator 2.0; explicit annotations, not an external event bus](https://docs.kyvvu.com/integrations/decorator/)

<!-- END GENERATED COVERAGE -->

## Version support

- python: `>=3.11`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

All standard kinds and verbs can be declared explicitly; no annotation means no event. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. For agent integrations, lifecycle paths outside the tool template are identified separately; this is a current limitation of template coverage.

### Operations with no event

Undecorated functions, direct I/O inside a decorated body, and model internals have no separate events.

### Decisions that cannot be enforced and fallback behaviour

A block raises KyvvuBlockedError before the body runs. Warnings are logged and execution continues. A gate is an explicitly decorated function; it is not an automatic approval prompt.

The decorator retains a hard policy denial even if application code or a
host fallback catches `KyvvuBlockedError`. Close with `kv.error_task(error=exc)`;
`kv.end_task()` instead records `task.error` and raises the retained denial.
A gate-only refusal may still be resolved by approval and a retry.

Kyvvu guarantees that the callable it directly wraps receives exactly the
arguments Kyvvu evaluated. Input transformers inside that callable are part of
the governed body. A declared `call_id` may be used only once per task; reuse
denies the invocation. Calls without a declared ID receive a unique ID.

When stacking input-transforming decorators, place Kyvvu innermost, next to the
function body, so it checks the transformed arguments. For example,
`@validate_call` must appear above `@kv.step(...)`. Kyvvu rejects a known
Pydantic validation wrapper in the opposite order. After a caught hard block,
`kv.end_task()` records `task.error` and raises the retained denial.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.
