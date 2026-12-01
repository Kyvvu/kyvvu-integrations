# Pydantic AI integration

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

`KyvvuCapability` imports Kyvvu's engine into a Pydantic AI agent process.
Add one instance to `Agent(capabilities=[capability])` to govern complete runs,
logical model requests and validated function tool execution. Blocks stop the
handler before execution. Each run gets a separate Kyvvu task, including a run
resuming deferred calls. Close the capability after all its runs finish.

## Install

Install `kyvvu-pydantic-ai==0.1.0`. It uses `pydantic-ai-slim`; existing full
`pydantic-ai` installations share that framework. Local mode needs only a policy
manifest, with no key. For platform use, obtain a key with `kyvvu connect`, set
`KV_API_KEY`, and pass `Config` to the capability. `api_url` defaults to
`https://platform.kyvvu.com`; `agent_key` is stable per home directory and can be
overridden. `register(config)` explicitly registers through the engine and
assigns no manifest; assign policies on the platform separately. No configuration
files or host globals are modified. Remove the capability to uninstall it;
attach it once per agent and reuse it across runs.

## Example

From the repository root:

```sh
uv run --no-sync --directory frameworks/kyvvu-pydantic-ai python examples/offline.py
```

This loads the manifest packaged inside `kyvvu_pydantic_ai/manifests`, executes
`safe`, and prints `ALLOWED: safe` and `BLOCKED: forbidden before execution`.
It uses the framework's local `TestModel`; no credentials, downloads or IP
connections are needed. Pass `template_path=` to replace the behaviour template;
use `BehaviorTemplate.overlay()` to prepare extensions and save the resulting
format-2 YAML. Retain the run-boundary rules when extending a live template.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| wrap_run | `run-start` → task.start | Captured |
| before_run | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| after_run | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| on_run_error | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| wrap_node_run | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| before_node_run | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| after_node_run | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| on_node_run_error | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| wrap_model_request | `model-request` → step.model | Captured |
| before_model_request | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| prepare_model_request | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| after_model_request | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| on_model_request_error | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| wrap_tool_validate | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| before_tool_validate | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| after_tool_validate | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| on_tool_validate_error | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| wrap_tool_execute | `tool-execute` → step.exec | Captured |
| before_tool_execute | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| after_tool_execute | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| on_tool_execute_error | Ignored: The corresponding wrapper settles its pending intent with result/error; not an independent context. | The corresponding wrapper settles its pending intent with result/error; not an independent context. |
| wrap_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| before_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| after_output_validate | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| on_output_validate_error | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| wrap_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| before_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| after_output_process | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| on_output_process_error | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| prepare_tools | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| prepare_output_tools | Ignored: Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. | Not subscribed: output validation, preparation and output functions are outside the function-tool execution surface. |
| handle_deferred_tool_calls | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| wrap_run_event_stream | Ignored: Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. | Not subscribed: stream notifications overlap execution wrappers or carry application-defined data; they are not authorization boundaries. |
| compact_history | Ignored: Not subscribed: internal compaction operations are not separately governed. | Not subscribed: internal compaction operations are not separately governed. |
| on_event | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
| resolve_model_id | Ignored: Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. | Not subscribed: run, logical model request and validated tool execution wrappers provide the selected boundaries without duplicate actions. |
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
3.13. Certification remains false; deterministic host runs do not establish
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
`not_capturable` entries in the catalogue. After/error tool and model hooks are
represented by completion of wrapper intents, without duplicate actions.

### Operations with no event

Direct Python calls outside an attached agent, provider-native tool execution,
output functions, realtime sessions and internal compaction are not governed.
Model messages and instruction content are omitted; prompt content has no
separate message action. A logical request wrapper may encompass several
fallback/retry attempts, so neither the eventual serving model nor each network
request is independently authorized. Deferred resumption starts a new task;
Kyvvu path history is not restored from model message history.

### Decisions that cannot be enforced and fallback behaviour

Ordinary denials propagate `KyvvuBlockedError`; blocked bodies do not run.
Warnings use the engine's Python warning, visible to the application, and allow
the body to proceed. Applications must not suppress warnings if users need them.
Tool blocks requiring only a passing human gate raise native `ApprovalRequired`.
Include `DeferredToolRequests` in the agent's output type and resume through
`DeferredToolResults`; only explicit native approval records a passing gate.
A denied approval never executes the body. The caller must authenticate human
approval; a model message or arbitrary question answer is not approval.
Gates on run/model boundaries cannot defer and remain hard blocks. Guardrail
gates are not converted to human approvals. Once a body has run, completion
observations cannot undo its side effects. Other outermost capabilities that
short-circuit or rewrite calls may bypass or change the governed handler;
place Kyvvu outside caches and do not install untrusted interception code.
Durable/realtime execution and cross-process resumption are unsupported.
