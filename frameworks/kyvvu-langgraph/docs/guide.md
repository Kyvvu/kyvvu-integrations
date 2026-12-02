# LangGraph

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

`kyvvu-langgraph` governs LangGraph tool and model callbacks. Its
`KyvvuLangGraphHandler` extends the LangChain handler with graph node metadata,
checkpointer thread identifiers and interrupt recording.

## Install

Run `pip install kyvvu-langgraph`.

Import the handler from its own package:

<!-- sample: langchain/langgraph -->
```python
from kyvvu_langgraph import KyvvuLangGraphHandler

handler = KyvvuLangGraphHandler(kv)
result = app.invoke(input_data, config={"callbacks": [handler]})
```
<!-- /sample -->

Pass the handler to the compiled graph through `config["callbacks"]`. The handler
opens and closes the task; do not wrap it in an explicit `kv.start_task()`.
See [LangChain](../../kyvvu-langchain/docs/guide.md) for shared tool declarations, template overrides
and callback behavior.

## Example

The package includes an offline example at `kyvvu-langgraph/examples/offline.py`.
From a repository checkout:

Run `uv run --all-extras --directory frameworks/kyvvu-langgraph python examples/offline.py`.

It runs a real `StateGraph`, loads `kyvvu_langgraph/manifests/example.yaml`
from the installed package, allows a local read, and blocks a write before the
tool body executes. No account, model key or network is needed.

Expected output: `ALLOWED: read_record`, then
`BLOCKED: write_record (body did not run)`.

## What Kyvvu sees

Each action has a `kind` field such as `step.model`, `step.resource`,
`step.message` or `step.gate`. Model calls, tool calls, retriever calls and custom events use the bundled
`langgraph` behavior template. The trace is flat; graph transitions add no
pseudo-steps. Steps carry `properties.langgraph.node_name` when the framework
provides it. Root `task.start` markers include checkpointer `thread_id` and
`checkpoint_ns` when provided. `GraphInterrupt` creates a pending `step.gate`
without an `output.decision`. The engine records its unanswered intent as
`output.status == "abandoned"` when the task closes.

## Version support

Requires Python 3.11 or newer and LangGraph `>=1.0,<2`. The package depends on
`kyvvu-langchain>=2.0.0,<3.0.0` and `kyvvu-engine>=2.0.0,<3.0.0`.

## Known limitations

- Graph node functions that make no instrumented callback create no action;
  policies on such work cannot fire.
- Internal chain callbacks collapse into the root task. `on_agent_finish` is
  ignored because root `on_chain_end` owns task closure.
- Operations performed outside framework callbacks are invisible. Instrument
  such helpers separately with the [decorator](../../kyvvu-decorator/docs/guide.md).
- A block raises `KyvvuBlockedError` before the call. A warn continues and emits
  a Python warning. LangGraph owns approval and resumption; an interrupt records
  a pending gate without a decision. Its unanswered intent is abandoned when
  the root task closes normally. Resuming creates a new task,
  related only by the shared thread identifier. Concurrent sibling calls have
  no guaranteed order; the handler does not serialize the graph dispatcher.


## Event coverage and limitations

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
| on_interrupt | `interrupt_gate` → step.gate | Captured |
| on_chain_start | `chain_start` → task.start | Captured |
| on_chain_end | `chain_end` → task.end | Captured |
| on_chain_error | `chain_error` → task.error | Captured |
| on_message_in | `message_in` → step.message GET | Captured |
| on_message_out | `message_out` → step.message POST | Captured |
| on_llm_start | `llm_start` → step.model | Captured |
| on_chat_model_start | `chat_model_start` → step.model | Captured |
| on_retriever_start | `retriever_start` → step.resource GET | Captured |
| on_tool_start | `tool_default` → step.resource POST | Captured |
| on_custom_event | `custom_event` → step.unknown | Captured |
| on_agent_action | Ignored: on_agent_action is not forwarded as an independent action by this callback handler. | on_agent_action is not forwarded as an independent action by this callback handler. |
| on_agent_finish | Ignored: on_agent_finish is not forwarded as an independent action by this callback handler. | on_agent_finish is not forwarded as an independent action by this callback handler. |
| on_llm_end | Ignored: on_llm_end completes or enriches an existing pending action; it has no separate template context. | on_llm_end completes or enriches an existing pending action; it has no separate template context. |
| on_llm_error | Ignored: on_llm_error completes or enriches an existing pending action; it has no separate template context. | on_llm_error completes or enriches an existing pending action; it has no separate template context. |
| on_llm_new_token | Ignored: on_llm_new_token is not forwarded as an independent action by this callback handler. | on_llm_new_token is not forwarded as an independent action by this callback handler. |
| on_retriever_end | Ignored: on_retriever_end completes or enriches an existing pending action; it has no separate template context. | on_retriever_end completes or enriches an existing pending action; it has no separate template context. |
| on_retriever_error | Ignored: on_retriever_error completes or enriches an existing pending action; it has no separate template context. | on_retriever_error completes or enriches an existing pending action; it has no separate template context. |
| on_retry | Ignored: on_retry is not forwarded as an independent action by this callback handler. | on_retry is not forwarded as an independent action by this callback handler. |
| on_stream_event | Ignored: on_stream_event is not forwarded as an independent action by this callback handler. | on_stream_event is not forwarded as an independent action by this callback handler. |
| on_text | Ignored: on_text is not forwarded as an independent action by this callback handler. | on_text is not forwarded as an independent action by this callback handler. |
| on_tool_end | Ignored: on_tool_end completes or enriches an existing pending action; it has no separate template context. | on_tool_end completes or enriches an existing pending action; it has no separate template context. |
| on_tool_error | Ignored: on_tool_error completes or enriches an existing pending action; it has no separate template context. | on_tool_error completes or enriches an existing pending action; it has no separate template context. |
| stream/values | Ignored: The values stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The values stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/updates | Ignored: The updates stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The updates stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/checkpoints | Ignored: The checkpoints stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The checkpoints stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/tasks | Ignored: The tasks stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The tasks stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/debug | Ignored: The debug stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The debug stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/messages | Ignored: The messages stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The messages stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |
| stream/custom | Ignored: The custom stream is not subscribed to by the callback integration; use callbacks for governed tools and models. | The custom stream is not subscribed to by the callback integration; use callbacks for governed tools and models. |

Catalogue sources:
- [langchain-core 1.6.10; synchronous callback API including inherited mixins](https://reference.langchain.com/python/langchain-core/callbacks/base/BaseCallbackHandler)
- [LangGraph 1.2.15 StreamMode API; snapshot 2026-12-01](https://docs.langchain.com/oss/python/langgraph/streaming)

<!-- END GENERATED COVERAGE -->

### AAG action kinds and verbs never emitted

The default template never emits step.exec, step.credential or step.self. Ordinary tools default to resource POST; GET/PATCH/DELETE require declarations or a custom template. task.idle is not emitted. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. For agent integrations, lifecycle paths outside the tool template are identified separately; this is a current limitation of template coverage.

### Operations with no event

Internal graph state transitions and operations inside nodes that emit no callback are invisible. Stream modes are not subscribed to by this integration.

### Decisions that cannot be enforced and fallback behaviour

Blocks stop model/tool calls through callback exceptions. Warnings are emitted through Python warnings. interrupt() creates a pending gate without a decision; its unanswered intent is abandoned when the root task closes normally. Resumption creates a new task linked by thread_id; it does not retroactively pass the earlier gate.


For checkpointed human approval, call `handler.approval("Perform this operation?")`
inside an agent node before its protected operation. The host interrupts first.
Import `approval_answer` from `kyvvu_langchain` (also exported by
`kyvvu_langgraph`), then resume with
`Command(resume=approval_answer(paused["__interrupt__"][0].value, True))`
from `langgraph.types`; pass `False` to deny. For multiple pending interrupts,
resume by ID: `Command(resume={item.id: approval_answer(item.value, True)})`.
The helper returns `{"kyvvu_approval": <request token>, "approved": bool}`.
Only an answer echoing the current request token records a completed human gate.
Bare booleans, mismatched tokens and non-boolean decisions raise `ValueError`
before authorisation. An answer to an unrelated native interrupt is refused.

The interrupt value contains `kind: kyvvu.approval`, `kyvvu_approval` (a stable
SHA-256 token), the gate name, human-readable question, and optional call
fingerprint. The token binds the name, question and fingerprint. Changing any
of these during resumption refuses the old answer. After a mismatch, start a
new task and obtain a new approval for the changed request. Old checkpoints
with boolean answers must also start a new task. Approval uses only public
`interrupt()` values and answers, with no checkpoint reads; async execution,
`durability="exit"` and delayed checkpoint savers are supported.

When the intended call is known, pass JSON-compatible tool identity and arguments:
`handler.approval("Perform this operation?", requested_call={"name": "operation", "args": {"value": "local"}})`.
The fingerprint uses SHA-256 over canonical JSON with sorted object keys;
non-JSON values and non-finite numbers are refused. Without `requested_call`,
only the name and question are bound. The application must pass the described
arguments to the protected call; the handler cannot infer a future call.

A denied gate cannot satisfy a policy that requires
approval, so the protected tool raises before its body runs.

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
A governed call uses the model's tool-call ID when present, otherwise the
LangChain run ID. Child runnables share approval occurrence counters within
their node execution, including when a parent invokes the same child again.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. LangGraph checkpoints a unique request
occurrence, so identical questions in different branches accept different answers.

LangGraph checkpoints approval answers, so resumption also works with a fresh
handler. Resuming a node replays its code from the beginning, including calls
before later interrupts. Each re-executed call runs and records a new step with
one completed gate immediately before it; the handler does not deduplicate
side effects or trace records across invocations. Keep approval and call order
stable during resumption because LangGraph matches answers by interrupt order.
Replay re-runs earlier calls with whatever arguments the current application
code passes. An already-approved call can therefore run with changed arguments
if application code changes between invocations without changing its approval
request identity. Binding approvals to the actual arguments of these earlier
replayed calls is not enforced. Deploy code changes only between tasks.
Put each approval and its protected operation together in a separate
checkpointed node or LangGraph task to avoid replaying that pair.

If a host recovery path such as `with_fallbacks` catches a hard block, the
handler retains it. When the root run completes, the handler records `task.error`
and raises the original `KyvvuBlockedError` from the root completion callback,
so a normal `invoke()` raises even if an inner fallback produced a result.
`handler.is_blocked` and `handler.blocked_exception` expose the retained block;
they reset when a new root task starts. Recovery outside the root invocation can
still catch that exception; callers must treat the retained block as failure.
The blocked action's body never runs. LangGraph's
`ToolNode(handle_tool_errors=True)` can turn the inner denial into an error
`ToolMessage`; the root completion still records `task.error` and raises.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.

Tool capture previews policies before validation. Final dispatch evaluates and stages the validated arguments as one action, preserving the call identity and approval window. Changed arguments retain `properties.original_input` as provenance on that action; no superseded action is inserted into history.
