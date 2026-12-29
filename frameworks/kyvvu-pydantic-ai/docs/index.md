# Pydantic AI integration

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## What it is

`KyvvuCapability` imports Kyvvu's engine into a Pydantic AI agent process.
Add one instance to `Agent(capabilities=[capability])` to govern complete runs,
logical model requests and validated function tool execution. Blocks stop the
handler before execution. Each run gets a separate Kyvvu task, including a run
resuming deferred calls. Close the capability after all its runs finish.

## Install

`kyvvu-pydantic-ai` is not yet released on PyPI. Install it from source:

```sh
pip install "kyvvu-pydantic-ai @ git+https://github.com/Kyvvu/kyvvu-integrations.git#subdirectory=frameworks/kyvvu-pydantic-ai"
```

It uses `pydantic-ai-slim`; existing full
`pydantic-ai` installations share that framework. Local mode needs no key and no
manifest: it uses `policy_file=`, then `KV_POLICY_FILE`, then the packaged example, and
logs a warning when it uses the example. For platform use, pass the connected settings explicitly
to `Config`, as shown below. `register(config)` registers through the engine and
assigns no manifest; assign policies on the platform separately. No configuration
files or framework globals are modified. Remove the capability to uninstall it;
attach it once per agent and reuse it across runs.

### With the platform

Install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

```python
from kyvvu_engine import KyvvuSettings
from kyvvu_pydantic_ai import Config, KyvvuCapability, register

settings = KyvvuSettings()
assert settings.api_key and settings.agent_key, "Run kyvvu connect first"
config = Config(
    api_key=settings.api_key,
    api_url=settings.api_url,
    agent_key=settings.agent_key,
)
register(config)
capability = KyvvuCapability(config=config)
# Attach to the Pydantic AI Agent; close capability after all runs finish.
```

## Example

Examples are source files and are not included in wheels. With Python and pip:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install ./frameworks/kyvvu-pydantic-ai
python frameworks/kyvvu-pydantic-ai/examples/offline.py
```

This loads the manifest packaged inside `kyvvu_pydantic_ai/manifests`, executes
`read_record`, and prints `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`:
deleting needs an approval, and Pydantic AI returns the call as a `DeferredToolRequests`.
It uses the framework's local `TestModel`; no credentials, downloads or IP
connections are needed. Pass `template_path=` to replace the behavior template;
use `BehaviorTemplate.overlay()` to prepare extensions and save the resulting
format-2 YAML. Retain the run-boundary rules when extending a live template.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| wrap_run | `run-start` → task.start | Captured |
| before_run | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| after_run | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| on_run_error | Ignored: Not independently emitted. Recovery can return success; a run-local hard-denial marker forces task.error and re-raises the denial. | Not independently emitted. Recovery can return success; a run-local hard-denial marker forces task.error and re-raises the denial. |
| wrap_node_run | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| before_node_run | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| after_node_run | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| on_node_run_error | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| wrap_model_request | `model-request` → step.model | Captured |
| before_model_request | Ignored: Not independently emitted. It may replace messages/settings; model dispatch captures the request after mutation hooks. | Not independently emitted. It may replace messages/settings; model dispatch captures the request after mutation hooks. |
| prepare_model_request | Ignored: Not independently emitted. Per-attempt changes are captured by the final model dispatch guard. | Not independently emitted. Per-attempt changes are captured by the final model dispatch guard. |
| after_model_request | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| on_model_request_error | Ignored: Recovery is not an authorization boundary. Final dispatch records failures; hard denials survive recovered responses through the run-local marker. | Recovery is not an authorization boundary. Final dispatch records failures; hard denials survive recovered responses through the run-local marker. |
| wrap_tool_validate | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| before_tool_validate | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| after_tool_validate | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| on_tool_validate_error | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| wrap_tool_execute | `tool-shell-write` → step.exec; `tool-shell` → step.exec; `tool-code` → step.exec; `tool-sql` → step.resource {{ sql_verb }}; `tool-url` → step.resource {{ tool_verb }}; `tool-file` → step.resource {{ tool_verb }}; `tool-execute` → step.resource {{ tool_verb }} | Captured |
| before_tool_execute | Ignored: Not independently emitted. It may replace arguments; the toolset dispatch guard authorizes the final arguments. | Not independently emitted. It may replace arguments; the toolset dispatch guard authorizes the final arguments. |
| after_tool_execute | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| on_tool_execute_error | Ignored: Recovery is not an authorization boundary. Final dispatch records failures; hard denials survive recovered results through the run-local marker. | Recovery is not an authorization boundary. Final dispatch records failures; hard denials survive recovered results through the run-local marker. |
| wrap_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| before_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| after_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| on_output_validate_error | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| wrap_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| before_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| after_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| on_output_process_error | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| prepare_tools | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| prepare_output_tools | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| handle_deferred_tool_calls | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| wrap_run_event_stream | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| compact_history | Ignored: Not subscribed: internal compaction operations are not separately governed. | Not subscribed: internal compaction operations are not separately governed. |
| on_event | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| resolve_model_id | Ignored: Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. | Not independently emitted; run lifecycle and final model/tool dispatch are the selected contexts. |
| for_agent | Ignored: Configuration/binding only; creates no AAG action. for_run supplies isolated task state. | Configuration/binding only; creates no AAG action. for_run supplies isolated task state. |
| for_run | Ignored: Configuration/binding only; creates no AAG action. for_run supplies isolated task state. | Configuration/binding only; creates no AAG action. for_run supplies isolated task state. |
| PartStartEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| PartDeltaEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| PartEndEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| FinalResultEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| EnqueuedMessagesEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| FunctionToolCallEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| FunctionToolResultEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| ToolAvailabilityDeltaEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| CapabilityLoadDeltaEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| ModelSettingsDeltaEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| OutputToolCallEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| OutputToolResultEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| DeferredToolRequestsEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| DeferredToolResultsEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| CompactionStartEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| CompactionEndEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| RealtimeTurnCompleteEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeInputSpeechStartEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeInputSpeechEndEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeOutputSpeechStartEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeOutputSpeechEndEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeResponseInterruptedEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeInputTranscriptionErrorEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeSessionReconnectEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| RealtimeSessionErrorEvent | Ignored: Realtime sessions are unsupported; no subscription or enforcement on this surface. | Realtime sessions are unsupported; no subscription or enforcement on this surface. |
| CustomEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| CapabilityEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| AgentRunResultEvent | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| run_finished | `run-end` → task.end | Captured |
| run_failed | `run-error` → task.error | Captured |
| tool_approval | `tool-approval` → step.gate | Captured |

Catalogue sources:
- [2.77.0](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/docs/hooks.md)
- [2.77.0](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/capabilities/abstract.py)
- [2.77.0](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/messages.py)
- [2.77.0](https://github.com/pydantic/pydantic-ai/blob/v2.77.0/pydantic_ai_slim/pydantic_ai/run.py)

<!-- END GENERATED COVERAGE -->

## Version support

Supported upstream range: `pydantic-ai-slim>=2.77.0,<2.78.0`, tested with 2.77.0.
Evidence uses version-tagged upstream documentation and the installed package.
Python 3.11 or later is required; this contribution was exercised with Python
3.13. Certification remains false; deterministic framework runs do not establish
hosted-provider or full policy-conformance verification.

## Known limitations

### AAG action kinds and verbs never emitted

The default template emits task.start, task.end, task.error, step.model,
step.exec and step.gate without verbs. It never emits step.resource,
step.message, step.self, step.credential, step.unknown or task.idle, or any
GET/POST/PATCH/DELETE verb. A replacement template can change step meaning.
Unknown tools remain generic execution; names do not prove their capabilities.

### Captured but ignored events and reasons

No independently captured contexts are ignored. Unsubscribed hooks and stream
events are enumerated with individual reasons in `events/ignored.yaml` and
`not_capturable` entries in the catalogue. Dispatch guards settle pending
model/tool intents. Error recovery is not an authorization boundary; a run-local marker retains hard Kyvvu denials.

### Operations with no event

Direct Python calls outside an attached agent, provider-native tool execution,
output functions, realtime sessions and internal compaction are not governed.
Prompt content has no separate message action. Each dispatched model attempt
is authorized after request hooks, including retries passing through the model
wrapper.
Native `FallbackModel` (also inside standard model wrappers) is rejected before
any provider runs because its per-attempt dispatch is not visible to the guard.
Messages and request parameters are available as
`raw['messages']` and `raw['model_request_parameters']` to replacement templates;
the default model action includes only model name, settings and streaming mode.
Model wrappers that supply cached or batch results without delegating to the
guarded model produce no provider dispatch action. Deferred resumption starts a
new task; Kyvvu path history is not restored from model message history.

### Decisions that cannot be enforced and fallback behavior

Input above the engine's payload limit is denied before the action runs.

Ordinary denials propagate `KyvvuBlockedError`; blocked bodies do not run.
Final dispatch binds the tool name, definition name, call ID and final arguments.
A changed tool identity or a failed/unmatched preflight mapping stops dispatch
with a `RuntimeError`, retained across recovery hooks. Template conditions see
complete tool arguments, message history, settings and request parameters under
a deterministic budget that scales linearly with input size. Oversized copied
payloads are shortened after classification and marked with bounded
`properties.template_truncation` provenance. The native tool/provider receives
its original arguments. The default model template does not copy message
history. Policies see the mapped action kind and derived classification fields;
policies that need a large value's suffix must derive that fact in the template
before the recorded payload is shortened. A mapping budget failure always stops
dispatch. Every exception from engine evaluation is a hard denial: the
action does not run, recovery cannot turn the run into success, and the original
exception is re-raised after recording `task.error`.

A rejected startup records one `task.start` attempt with
`properties.start_rejected: true`, followed by one `task.error`. The start record
describes the rejected attempt, not authorization to run. This follows the
engine's boundary contract: blocked task boundaries are not recorded by
evaluation, a start must be recorded before a terminal, and `end_task` is called
only after a start has been recorded. Invalid reserved metadata on a rejected
start is omitted from its attempt record; the terminal retains the error.

If completion mapping fails, recording preserves the authorized action identity
and kind with an explicit `capture_failed` output and `output_truncated` marker.
Warnings use the engine's Python warning, visible to the application, and allow
the body to proceed. Applications must not suppress warnings if users need them.
Tool blocks requiring only a passing human gate raise native `ApprovalRequired`.
Include `DeferredToolRequests` in the agent's output type and resume through
`DeferredToolResults`; only explicit native approval records a passing gate.
A denied approval never executes the body. Approval provenance is the
application's responsibility: callers supply `DeferredToolResults` and must
authenticate and bind each approval to the intended pending call. Fabricated
history plus caller-supplied approvals is not authenticated by this integration.
For per-call approval, set `bind: action` on `step_requires_gate`:

```yaml
params:
  target_kinds: [step.exec]
  gate_kind: human
  bind: action
```

The completed gate records `properties.approves` equal to the framework
`tool_call_id`, while the action records it as `properties.call_id`. The engine
matches those values under `bind: action`, including interleaved calls.
A later unapproved call is deferred before its body runs.

Gates on run/model boundaries cannot defer and remain hard blocks. Guardrail
gates are not converted to human approvals. Once a body has run, completion
observations cannot undo its side effects. Ordinary before/prepare hooks and
outer execution/model/toolset wrappers may rewrite requests; final dispatch guards authorize their replacements. Hard
blocks cannot be converted into successful runs by ordinary recovery hooks.
The integration governs the agent's calls as dispatched through Pydantic AI's
toolsets. It does not defend against application code that deliberately
substitutes the executable tool under an authorized name. An identity check
at the guard cannot bind what trusted application code subsequently executes.
Custom innermost wrappers installed after the guard, toolset implementations
and providers remain trusted application code: they must faithfully dispatch
the arguments they receive. Code that bypasses the guarded delegate, removes
Kyvvu, or performs side effects inside hooks is outside this boundary.
Output functions and validators are also outside it. Hosted providers, live
MCP transport and arbitrary interception code are not verified by local tests.
Durable/realtime execution and cross-process resumption are unsupported.
