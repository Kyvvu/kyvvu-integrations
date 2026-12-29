# Decorator

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## What it is

Decorates Python functions with explicit action annotations. The function body runs only after the engine allows the intended action.

`kyvvu` is the decorator integration: it registers the agent, runs its tasks, and evaluates each step with the [engine](https://docs.kyvvu.com/engine) in your process. The decorator on this page is its most direct use. The [LangChain](https://docs.kyvvu.com/integrations/langchain/), [LangGraph](https://docs.kyvvu.com/integrations/langgraph/) and [CrewAI](https://docs.kyvvu.com/integrations/crewai/) framework integrations build on the same decorator integration, so the tasks, options and verdicts described here apply to them too. The [Pydantic AI](https://docs.kyvvu.com/integrations/pydantic-ai/) framework integration uses native toolsets, deferred tool approvals and model wrappers.

## Install

```bash
pip install kyvvu
```

Without an API key, Kyvvu runs locally. For platform registration, import
`KyvvuSettings` from `kyvvu_engine`, construct
`Kyvvu(settings=KyvvuSettings(), framework="decorator")` and call
`register_agent(name=...)`. Registration uses `PlatformClient.register_agent`
with `metadata.integration` and assigns no manifest. Register before executing
framework callbacks.

Install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.


## Example

Examples are source files and are not included in wheels. With Python and pip:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu
python frameworks/kyvvu-decorator/examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `delete_record` before its body runs. Only the allowed operation appears in the returned execution list.

## Basic usage

Wrap each function with `@kv.step(kind, verb)`. The decorator handles the evaluate-execute-record cycle automatically.

This setup runs offline without `KV_API_KEY`, using the packaged example manifest.
To use your own manifest, set `KV_POLICY_FILE` or pass `Kyvvu(policy_file="manifest.yaml")`.
After `kyvvu connect` writes `.env`, the same code registers with the platform.
The `llm` and `db` objects below stand for your model and database clients.

<!-- sample: decorator/basic -->
```python
from dataclasses import replace

from kyvvu import Kyvvu, ActionKind, Verb
from kyvvu_engine import KyvvuSettings

settings = KyvvuSettings()
if settings.api_key:
    # Connected: register using the agent key from .env.
    kv = Kyvvu(settings=settings)
    kv.register_agent(
        name="My Bot",
        purpose="Customer support triage and response",
        declared_tools=["read_ticket"],
    )
else:
    # Offline: supply a local identity and declare tools without registration.
    kv = Kyvvu(
        agent_id="my-bot",
        settings=replace(settings, declared_tools=["read_ticket"]),
    )

@kv.step(ActionKind.step_model)
def chat(prompt: str) -> str:
    return llm.complete(prompt)

@kv.step(ActionKind.step_resource, Verb.GET)
def read_ticket(ticket_id: str) -> dict:
    return db.get_ticket(ticket_id)
```
<!-- /sample -->

Connected registration assigns no manifest. Select the agent's policies in your workspace before relying on platform enforcement.

In local mode the decorator loads its [example manifest](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-decorator/README.md#manifests), with six policies: deleting and running code need an approval, and so on. It is an example, not a guarantee that an agent is secure.

`declared_tools` matters for a manifest that only allows declared tools, such as `owasp-agentic-default.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests). It blocks any `step.resource`, `step.exec` or `step.credential` whose step name is not on that list, and blocks all of them when the list is empty. A decorated step's name is the function's name, so `read_ticket` is declared above; `chat` is a `step.model` and needs no entry.

Steps belong to a task. A decorated function called outside
`kv.start_task()` / `kv.end_task()` raises
`KyvvuConfigError("no active task; call kv.resume_task(task_id) in this context")` — it is not evaluated, and it does not run. `end_task()` is also
what **flushes**: it queues the task's buffered steps for delivery to the platform
(or your configured `log_location`), and without it nothing is persisted.
`end_task()` does not wait for delivery, which a background worker does, so a
short script should finish with `kv.flush()` (an exit flush waits about 2 s as a
backstop).

<!-- sample: decorator/task -->
```python
task_id = kv.start_task()
try:
    chat("Hello")
finally:
    kv.end_task(task_id)
```
<!-- /sample -->

When `chat("Hello")` is called inside a task:

1. The decorator constructs a `Behavior` with `kind=step.model`, `verb=None`, `step_name="chat"`.

2. It calls `evaluate()` — the engine checks policies against the task history.

3. If allowed, the function executes.

4. The completed step (with output) is recorded into history via `record()`.

5. If blocked, the blocked step is recorded, `KyvvuBlockedError` is raised and the function does not execute. The task stays open.

## Task lifecycle

Use `ActionKind.task_start` and `ActionKind.task_end` to mark task boundaries:

<!-- sample: decorator/lifecycle -->
```python
@kv.step(ActionKind.task_start)
def begin_task(self):
    return self._read_inbox()

@kv.step(ActionKind.task_end)
def finish(self):
    pass  # triggers log flush
```
<!-- /sample -->

Or use the programmatic API:

<!-- sample: decorator/programmatic -->
```python
task_id = kv.start_task()
try:
    result = my_agent_function()
except Exception as e:
    kv.error_task(error=e)
    raise
else:
    kv.end_task()
```
<!-- /sample -->

All three lifecycle methods (`start_task`, `end_task`, `error_task`) accept optional `context=`, `properties=`, and `meta=` kwargs for template matching and caller overrides.

## Decorator arguments

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `kind` | `ActionKind` | required | The behavior (`ActionKind.step_model`, `ActionKind.step_resource`, etc.). |
| `verb` | `Verb` | `None` | HTTP-style verb (`Verb.GET`, `Verb.POST`, etc.). |
| `step_name` | `str` | function name | Human-readable step name. Defaults to the decorated function's `__name__`. |
| `properties` | `dict` | `{}` | Structured metadata merged into the Behavior's properties. |
| `meta` | `dict` | `None` | Framework-specific metadata (parent task ID, etc.). |
| `capture_input` | `bool` | `True` | Whether to capture function arguments as the Behavior's `input`. |
| `capture_output` | `bool` | `True` | Whether to capture the return value as the Behavior's `output`. |

Decorator steps use the explicit `verb=` argument. The `read_only_tools` and `write_tools` constructor options apply to LangChain, LangGraph and CrewAI tool callbacks, not to decorated steps.

### Input enforcement

Kyvvu guarantees that the callable it directly wraps receives exactly the
arguments Kyvvu evaluated. Input transformers inside that callable are part of
the governed body. A declared `call_id` may be used only once per task; reuse
denies the invocation. Calls without a declared ID receive a unique ID.

When stacking input-transforming decorators, place Kyvvu innermost, next to the
function body, so it checks the transformed arguments. For example,
`@validate_call` must appear above `@kv.step(...)`. Kyvvu rejects a known
Pydantic validation wrapper in the opposite order. After a caught hard block,
`kv.end_task()` records `task.error` and raises the retained denial.

## Properties example

Include `get_customer` in the `declared_tools` passed to `register_agent()`
before calling this resource step, just as `read_ticket` is declared above.

<!-- sample: decorator/properties -->
```python
@kv.step(ActionKind.step_model,
         properties={"model": "gpt-4o", "provider": "openai"})
def generate_reply(self, email):
    return llm.complete(email["body"])

@kv.step(ActionKind.step_resource, Verb.GET,
         properties={"target": {"system": "salesforce", "table": "customer-data"}})
def get_customer(self, customer_id):
    return sf.query(customer_id)
```
<!-- /sample -->

Properties are deep-merged with template output. See [Templates](https://docs.kyvvu.com/concepts/templates/) for merge semantics.

## Async support

The decorator automatically detects `async def` functions:

<!-- sample: decorator/async -->
```python
@kv.step(ActionKind.step_model)
async def chat(prompt: str) -> str:
    return await openai_client.chat.completions.create(
        model="gpt-4o", messages=[{"role": "user", "content": prompt}]
    )
```
<!-- /sample -->

Policy evaluation and recording are synchronous (sub-millisecond, in-process). Only the decorated function call is awaited. Error handling, blocked-step propagation, and task lifecycle work identically to sync functions.

## Concurrent tasks in web servers

In web servers where multiple requests are handled concurrently, the decorator integration uses a `ContextVar` to track the active `task_id` per execution context. Each thread or asyncio task gets its own task.

<!-- sample: decorator/request -->
```python
# Each request handler starts its own task:
task_id = kv.start_task()
# ... all @kv.step calls in this context use this task_id ...
kv.end_task()
```
<!-- /sample -->

A new request or thread does not inherit the task. Call `kv.resume_task(task_id)` before a decorated step, for a task this `Kyvvu` client started and has not ended, or pass `task_id=` to `kv.add_step()` and the task methods. A context with no selected task never attaches to a lone open task: the step raises `KyvvuConfigError`.

## Handling blocks

When a policy blocks a step, the engine records the blocked step (`output.status` is `blocked`, with `meta["kyvvu.eval"]`), the decorator raises `KyvvuBlockedError`, and leaves the task open until the caller closes it. A hard denial remains a task failure even if application code catches it:

<!-- sample: decorator/blocks -->
```python
from kyvvu import KyvvuBlockedError

try:
    result = run_dangerous_action()
except KyvvuBlockedError as exc:
    print(f"Blocked: {exc}")
    print(f"Risk score: {exc.result.risk_score}")
    for p in exc.result.policies:
        if p.violated:
            print(f"  - {p.name} ({p.severity})")
```
<!-- /sample -->

The caller decides what comes next:

- **Give up on the task**: `kv.error_task(task_id)` records `task.error` and closes it, `kv.end_task(task_id)` after a hard denial records `task.error` and raises that denial. `error_task` on a task that is already closed raises.
- Resolve a gate-only refusal and retry in the same task: record a `step.gate` (a decorated gate, or `kv.add_step(kind="step.gate", ...)`), then call the action again. The blocked attempt stays in the history but is ignored by `step_requires_gate` and `step_requires_predecessor`, and `step_directly_preceded_by` looks past it.
- **Do nothing**: a task nobody closes is evicted by the stale-task sweeper after `KV_TASK_MAX_AGE_SECONDS`. Later calls into it raise `KyvvuConfigError`.

The decorator retains a hard policy denial even if application code or a
framework fallback catches `KyvvuBlockedError`. Close with `kv.error_task(error=exc)`;
`kv.end_task()` instead records `task.error` and raises the retained denial.
A gate-only refusal may still be resolved by approval and a retry.

## Gates: pass on a normal return

A function decorated with `kind="step.gate"` passes only when it returns normally. A normal return records `output.decision = "pass"`; raising `kyvvu.GateDenied` records `"deny"` and propagates to the caller. A function that only prints or returns "denied" records a pass, so deny by raising:

<!-- sample: decorator/gate -->
```python
from kyvvu import GateDenied, ActionKind

@kv.step(ActionKind.step_gate, properties={"kind": "human"})
def human_approval(action: str) -> None:
    if not ask_human(action):
        raise GateDenied(f"{action} refused")
```
<!-- /sample -->

Any other exception also records `output.decision = "deny"` and propagates. `GateDenied` is not a `KyvvuBlockedError`: a block is a policy's verdict on a step, a denial is the gate function's own decision, so `except KyvvuBlockedError` around a governed call does not swallow it. `properties.kind` defaults to `human`; set it to `guardrail` for an automated check. The decorator records the decision even when `capture_output=False`.

For per-call human approval, use `step_requires_gate` with `gate_kind: human` and `bind: action`. Record the protected call's non-empty `properties.call_id` on the passed gate as `properties.approves`. The engine requires equality, so another call cannot borrow that approval. A declared call ID is single-use within a task; calls without one receive a unique ID.

| Field | Meaning |
| --- | --- |
| Policy `bind: action` | Requires approval of this call. |
| Action `properties.call_id` | Identifies the protected invocation. |
| Gate `properties.approves` | Names the call this human gate approves. |
| Gate `output.decision` | Must be `pass`; a denied gate does not authorize the call. |

## Do not decorate a framework tool

When a framework handler (`KyvvuLangChainHandler` and friends) runs a tool, it already records that tool. Decorating the tool function with `@kv.step` would record the call twice, so calling it raises `KyvvuConfigError`. Decorate a helper the tool calls instead, or use `kv.add_step(...)` inside the tool. See [LangChain](https://docs.kyvvu.com/integrations/langchain/).

## How the decorator uses templates

See [Templates](https://docs.kyvvu.com/concepts/templates/) for context keys and match declarations.

The decorator passes its arguments through the template system before constructing a Behavior. The match context has `kind`, `verb` (when declared), `name` (the function's name) and `kwargs` (the function's arguments by parameter name). The template can:

- Map the function's `name` to additional properties (e.g. "if `name` starts with `db_`, set `target.system = postgres`"), with `name_pattern`.
- Override `kind` based on naming conventions.
- Set default properties for all steps of a given type.

`step_name` is an output field of a rule, not something a rule can match on; to match on the function's name use `name` or `name_pattern`. `{{ kwargs.url }}` resolves only if the function has a parameter called `url`.

To use a custom template:

<!-- sample: decorator/template -->
```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate

template = BehaviorTemplate.from_path("my_template.yaml")
kv = Kyvvu(settings=KyvvuSettings(), template=template)
kv.register_agent(
    name="Bot",
    purpose="Customer support triage and response",
    declared_tools=["read_ticket"],
)
```
<!-- /sample -->

A custom template **replaces** the built-in `decorator` template, and it also governs `start_task()`, `end_task()`, `error_task()` and `idle_task()`, so it must match all four `task.*` types (by `kind`). Start from `kyvvu template show decorator > my_template.yaml` (the `kyvvu` command, from `kyvvu-cli`). The template changes how steps are built, not where the agent's id comes from: with an API key, `start_task()` still needs `register_agent()` (or `Kyvvu(agent_id=...)`) first, and raises `KyvvuConfigError: no agent_id` without it. Without an API key, the agent key is the ID. `template=None` means no template: `@kv.step` and `kv.add_step` still work, built from their own arguments, but `start_task()` refuses because there is no rule to build a boundary from. See [Write a template](https://docs.kyvvu.com/how-to/template-authoring/).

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

See the generated table above for individual events and reasons, and [LangChain capture conventions](https://docs.kyvvu.com/integrations/langchain/#captured-but-ignored-events-and-reasons).

### Operations with no event

Undecorated functions, direct I/O inside a decorated body, and model internals have no separate events.

### Decisions that cannot be enforced and fallback behavior

Input above the engine's payload limit is denied before the action runs.

A block raises KyvvuBlockedError before the body runs. Warnings are logged and execution continues. A gate is an explicitly decorated function; it is not an automatic approval prompt.

The decorator retains a hard policy denial even if application code or a
framework fallback catches `KyvvuBlockedError`. Close with `kv.error_task(error=exc)`;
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
