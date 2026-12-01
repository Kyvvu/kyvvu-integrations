# LangGraph

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](../../../STATUS.md)).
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

## What Kyvvu sees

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

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. For agent integrations, lifecycle paths outside the tool template are identified separately; this is a current limitation of template coverage.

### Operations with no event

Internal graph state transitions and operations inside nodes that emit no callback are invisible. Stream modes are not subscribed to by this integration.

### Decisions that cannot be enforced and fallback behaviour

Blocks stop model/tool calls through callback exceptions. Warnings are emitted through Python warnings. interrupt() is recorded as a denied gate with interrupted status. Resumption creates a new task linked by thread_id; it does not retroactively pass the earlier gate.


For checkpointed human approval, call `handler.approval("Perform this operation?")`
inside an agent node before its protected operation. The host interrupts first;
resume with `Command(resume=True)` or `Command(resume=False)` from
`langgraph.types`. Only that boolean answer records a completed human gate.
Other answers are refused. A denied gate cannot satisfy a policy that requires
approval, so the protected tool raises before its body runs.
