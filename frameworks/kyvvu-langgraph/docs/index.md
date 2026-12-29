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

### Local, with no account

No API key and no `agent_id` are needed:

```python
from kyvvu import Kyvvu
from kyvvu_langgraph import KyvvuLangGraphHandler

kv = Kyvvu(framework="langgraph")
handler = KyvvuLangGraphHandler(kv)
# app.invoke(input_data, config={"callbacks": [handler]})
```

This enforces the example manifest in `kyvvu_langgraph` and prints the trace. The client
logs a warning that names the example it uses. Deleting and running code need an approval in
this example. The [README](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langgraph/README.md#manifests)
lists its policies, the other manifest in the package, and how to label a tool and give an approval.
Pass `policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own manifest.

### With the platform

Install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

Create and register the client before invoking your compiled graph:

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings

kv = Kyvvu(settings=KyvvuSettings(), read_only_tools=["read_record"])
kv.register_agent(
    name="Support graph",
    purpose="Read customer records and process authorized record updates",
    owner_id="ai-governance@example.com",
    declared_tools=["read_record", "write_record"],
)
```

Use your graph's actual tool names in `declared_tools`;
`read_only_tools` classifies `read_record` as a read.
Registration assigns no manifest; select the agent's policies in your workspace.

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
See [LangChain](https://docs.kyvvu.com/integrations/langchain/) for shared tool declarations, template overrides
and callback behavior.

## Example

Examples are source files and are not included in wheels. With Python and pip:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langgraph
python frameworks/kyvvu-langgraph/examples/offline.py
```

It runs a real `StateGraph`, loads `kyvvu_langgraph/manifests/example.yaml`
from the installed package, allows a local read, and blocks a delete before the
tool body executes, because nobody approved it. No account, model key or network is needed.

Expected output: `ALLOWED: read_record`, then
`BLOCKED: delete_record (body did not run)`.

## What Kyvvu sees

Each action has a `kind` field such as `step.model`, `step.resource`,
`step.message` or `step.gate`. Model calls, tool calls, retriever calls and custom events use the bundled
`langgraph` behavior template. The trace is flat; graph transitions add no
pseudo-steps. Steps carry `properties.langgraph.node_name` when the framework
provides it. Root `task.start` markers include checkpointer `thread_id` and
`checkpoint_ns` when provided. `GraphInterrupt` creates a pending `step.gate`
without an `output.decision`. The engine records its unanswered intent as
`output.status == "abandoned"` when the task closes.

A run that pauses with `interrupt()` keeps its task open. The run that resumes it with `Command(resume=...)` on the same thread continues that task, in the same process and until the task expires, by default after an hour. A resume in another process, with another `Kyvvu` client or after the task expired raises `KyvvuConfigError`. The graph has to be the top-level run, with the handler and the `thread_id` in its own config. When the graph runs inside another runnable and only the inner call has the `thread_id`, the resumed run is a new task, and the handler logs the warning described below.

A callback cannot see a pause from `interrupt_before` or `interrupt_after`. The handler closes the task there, and the run that resumes with `None` opens a new task and logs a warning: policies that look at earlier steps do not see the steps from before the pause. The same holds for a run that is resumed with `None` after an error. Use `interrupt()` when the earlier steps have to count.

The behavioral trace stays flat — there are no node-transition pseudo-steps. The shared `KyvvuLangChainHandler` can also receive graph callbacks; use `KyvvuLangGraphHandler` for graph metadata and interrupt recording.

| Graph detail | Trace |
| --- | --- |
| Originating node | `properties.langgraph.node_name`, when callback metadata supplies it. |
| Checkpointer identity | Root `task.start` properties include `thread_id` and `checkpoint_ns`, when provided. |
| `GraphInterrupt` | A pending `step.gate` without `output.decision`; unanswered intent becomes `abandoned` at normal task closure. Kyvvu's own question, from `handler.approval()` or `on_block="ask"`, records only the gate of that question. |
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
| on_tool_start | `tool_declared_exec` → step.exec; `tool_declared` → {{ declared_kind }} {{ tool_verb }}; `tool_shell_write` → step.exec; `tool_shell` → step.exec; `tool_code` → step.exec; `tool_sql_schema` → step.resource GET; `tool_sql` → step.resource {{ sql_verb }}; `tool_todos` → step.self POST; `tool_requests_get` → step.resource GET; `tool_url` → step.resource {{ tool_verb }}; `tool_file` → step.resource {{ tool_verb }}; `tool_default` → step.resource {{ tool_verb }} | Captured |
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

Requires Python 3.11 or newer and LangGraph `>=1.1.5,<2`. The package depends on
`kyvvu-langchain>=2.1.0,<3.0.0` and `kyvvu-engine>=2.0.0,<3.0.0`.

## Known limitations

### AAG action kinds and verbs never emitted

The default template emits step.credential only for a tool that states that kind in its own metadata. Tools are mapped as in the [LangChain integration](https://docs.kyvvu.com/integrations/langchain/#tools). task.idle is not emitted. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

- Internal chain callbacks collapse into the root task. `on_agent_finish` is
  ignored because root `on_chain_end` owns task closure.

See the generated table above for individual events and reasons, and [LangChain capture conventions](https://docs.kyvvu.com/integrations/langchain/#captured-but-ignored-events-and-reasons).

### Operations with no event

- Operations performed outside framework callbacks are invisible. Instrument
  such helpers separately with the [decorator](https://docs.kyvvu.com/integrations/decorator/).

- Graph node functions that make no instrumented callback create no action;
  policies on such work cannot fire.

Internal graph state transitions and operations inside nodes that emit no callback are invisible. Stream modes are not subscribed to by this integration.

### Decisions that cannot be enforced and fallback behavior

- A block raises `KyvvuBlockedError` before the call. A warn continues and emits
  a Python warning. LangGraph owns approval and resumption; an interrupt records
  a pending gate without a decision. Its unanswered intent is abandoned when
  the root task closes normally. A run resumed with `Command(resume=...)` continues its task. Concurrent sibling calls have
  no guaranteed order; the handler does not serialize the graph dispatcher.

Input above the engine's payload limit is denied before the action runs.

Blocks stop model/tool calls through callback exceptions. Warnings are emitted through Python warnings. interrupt() creates a pending gate without a decision; its unanswered intent is abandoned when the root task closes normally. A run resumed with Command(resume=...) continues its task, in the same process and until the task expires; the resume does not retroactively pass the earlier gate. A run resumed with None after interrupt_before, interrupt_after or an error is a new task, and the handler logs a warning.

See [LangChain human approval](https://docs.kyvvu.com/integrations/langchain/#human-approval) for checkpointed approval and the interrupt value.

See [LangChain approval call binding](https://docs.kyvvu.com/integrations/langchain/#human-approval) for requested-call fingerprints.

A denied gate cannot satisfy a policy that requires
approval, so the protected tool raises before its body runs.

See [LangChain human approval](https://docs.kyvvu.com/integrations/langchain/#human-approval) for per-call approval.

See [LangChain human approval](https://docs.kyvvu.com/integrations/langchain/#human-approval) for checkpoint resumption and replay.

See [LangChain recovery after a hard block](https://docs.kyvvu.com/integrations/langchain/#recovery-after-a-hard-block).

See [LangChain final input enforcement](https://docs.kyvvu.com/integrations/langchain/#final-input-enforcement).
