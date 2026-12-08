# Event evidence

The catalogue transcribes Pydantic AI **2.77.0**, using the versioned upstream
[hook guide](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/docs/hooks.md),
[capability API implementation and docstrings](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/capabilities/abstract.py),
[message/event schemas](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/messages.py),
and [run result schema](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/run.py).
The upstream project uses MIT; no upstream implementation is copied.

The hook-table transcription was cross-checked against the installed
`AbstractCapability` public methods and the `AgentStreamEvent` union, including
optional realtime notifications. `AgentRunResultEvent` is listed separately.
`compact_history`, `for_agent`, `for_run`, `on_event`, and `resolve_model_id`
supplement the hook tables.
Configuration contributions (`get_*`), serialization, ordering and event listener
registration methods are configuration APIs, rather than dispatched events.
`Hooks.on.event` and `Agent.on_event` deliver the listed event classes, not an
additional operation. Custom and capability events can contain arbitrary
application-defined subclasses, which cannot be exhaustively enumerated.

The reviewed transcription was passed to the factory catalogue importer, then
compared to the versioned guide before moving its output here. `payload_fields`
describe the upstream API, not a claim that every field is captured. Nested
paths retain upstream spelling. Descriptions distinguish preflight hooks from
post-execution observations. Every unused event has both an ignore reason and
a `not_capturable` explanation. The latter means this integration does not emit
that independent context, not that upstream cannot emit the event.

`tests/host.py` drives actual `Agent.run_sync` calls using `FunctionModel`, local
function tools, deterministic call IDs, a tool exception, a model exception and
native deferred approval resumption. A spy on `BehaviorTemplate.capture` recorded
the original replay inputs and the preflight contexts in `captured.yaml` before
rule assignment. A recording test runner is used for capture replay only;
`tests/test_native.py` and `examples/offline.py` use the real engine runner.
Random Kyvvu task/action IDs and timestamps are transport envelope fields and
are never frozen into context evidence. No accounts or external services are used.
Expectations were reviewed separately from capture and are stored explicitly;
tests never compute them from the template.

The factory proposer was run with the pending captures and empty ignore list.
Its lifecycle message guesses and approval execution guess were rejected.
Run boundaries have no verb or input/output; model requests are `step.model`;
validated arbitrary Python function execution is `step.exec`, not an inferred
file/network/shell operation. A native approved resumption yields `step.gate`.
No tool name is trusted or assigned extra capabilities by capture code.

Captured field meanings:

- `prompt` is the run's original `ctx.prompt`; task boundaries deliberately do
  not emit it as AAG input. No synthetic user-message action is inferred.
- `model_name`, `model_settings`, and `streaming` describe each final model
  dispatch, after request mutation hooks. `messages` and
  `model_request_parameters` are unchanged dataclass payloads available to
  replacement templates; the default model action includes only request metadata.
- `call` is the dataclass payload, including `tool_name`, original `args` and
  `tool_call_id`. `args` alongside it is the validated argument dictionary
  actually passed to the wrapped toolset after mutation hooks. `tool_def`
  contains the framework's definition and schemas. These are capture data, not classification hints.
- A wrapper completion supplies `result` or `error` to the same template event
  with the same action ID. The template owns the resulting output dictionary.
  These enrich a pending action rather than creating independent events.
- `run_finished` and `run_failed` are explicitly synthetic wrapper outcomes.
  The latter includes `error` and `error_type`, including cancellation.
- `tool_approval` is explicitly synthetic: the framework has set
  `ctx.tool_call_approved is True` while resuming a validated call.
  `completed` is supplied only when recording the gate, so its preflight has
  no output and its completion records `output.decision: pass`. The approved
  `tool_call_id` is retained; no await or action separates its completed gate
  from evaluation of that call.

Output functions, provider-native tools, direct calls outside the attached
agent, custom events and realtime sessions have no governed execution context.
After/error callbacks are not subscribed separately. Dispatch guards settle
pending actions; a run-local hard-denial marker prevents framework recovery from
recording task.end or returning success after a Kyvvu block.

Capture fixtures drive a real Agent/FunctionModel with a mocked runner and prove
mapping only. `test_native.py` and `test_denials.py` use the real engine and framework
to cover the named local enforcement paths, including hook argument replacement,
model request mutation (streaming too), two-call approval and recovery. These
are focused regressions, not evidence for every provider, custom toolset or
completion path. Hosted providers and live MCP transports are not tested.
