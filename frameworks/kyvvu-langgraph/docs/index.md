# LangGraph

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

## What it is

Connects LangGraph graph callbacks to Kyvvu, extending the LangChain handler with node metadata, thread identifiers and interrupt capture. Import KyvvuLangGraphHandler from kyvvu_langgraph.

## Install

```bash
pip install kyvvu-langgraph
```

Without an API key, Kyvvu runs locally. For platform registration, construct `Kyvvu(api_key=..., framework="langgraph")` and call `register_agent(name=...)`. The API key is the only credential. The URL defaults to `https://platform.kyvvu.com`; a stable machine/user agent key is derived and can be overridden with `agent_key=`. Registration uses PlatformClient.register_agent with `metadata.integration` and assigns no manifest. Register before executing framework callbacks.

## Example

From this integration's source directory after installing its test extras:

```bash
python examples/offline.py
```

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `write_record` before its body runs. Only the allowed operation appears in the returned execution list.

This complete offline example passes the handler via `config` and governs a declared echo tool:

<!-- sample: langchain/graph -->
```python
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph

from kyvvu import Kyvvu
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu_langgraph import KyvvuLangGraphHandler


class State(TypedDict):
    message: str


@tool
def echo(message: str) -> str:
    """Return the input for this offline example."""
    return f"Received {message}"


def respond(state: State, config: RunnableConfig) -> State:
    return {"message": echo.invoke(state["message"], config=config)}


graph = StateGraph(State)
graph.add_node("respond", respond)
graph.add_edge(START, "respond")
graph.add_edge("respond", END)
app = graph.compile()

kv = Kyvvu(
    api_key="", agent_id="echo-graph", framework="langgraph",
    policies=load_manifest_policies(str(files("kyvvu_langgraph") / "manifests" / "example.yaml")),
    declared_tools=["echo"],
    read_only_tools=["echo"],
    log_location="none",
)
input_data = {"message": "Hello"}
handler = KyvvuLangGraphHandler(kv)
try:
    result = app.invoke(input_data, config={"callbacks": [handler]})
    assert result["message"] == "Received Hello"
    print(result["message"])
finally:
    kv.runner.stop()
```
<!-- /sample -->

## What Kyvvu sees

The behavioral trace stays flat — there are no node-transition pseudo-steps. The shared `KyvvuLangChainHandler` can also receive graph callbacks; use `KyvvuLangGraphHandler` for graph metadata and interrupt recording.

| Graph detail | Trace |
| --- | --- |
| Originating node | `properties.langgraph.node_name`, when callback metadata supplies it. |
| Checkpointer identity | Root `task.start` properties include `thread_id` and `checkpoint_ns`, when provided. |
| `GraphInterrupt` | A pending `step.gate` without `output.decision`; unanswered intent becomes `abandoned` at normal task closure. |
| Graph transitions and stream modes | No synthetic node-transition actions; stream modes are not subscribed to. |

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

## Version support

- langgraph: `>=1.0,<2`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

The default template never emits step.exec, step.credential or step.self. Ordinary tools default to resource POST; GET/PATCH/DELETE require declarations or a custom template. task.idle is not emitted. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. Lifecycle boundaries use the same behavior template as operation contexts.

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
new task and obtain a new approval for the changed request. A checkpoint with a bare boolean answer requires a new task. Approval uses only public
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
