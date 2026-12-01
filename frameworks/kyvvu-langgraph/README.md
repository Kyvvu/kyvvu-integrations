# kyvvu-langgraph

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../STATUS.md)).
<!-- END GENERATED STATUS -->

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


Govern LangGraph tool and model calls with Kyvvu. The handler extends
`KyvvuLangChainHandler` with node metadata, checkpointer thread identifiers and
`GraphInterrupt` recording as `step.gate`.

```sh
pip install kyvvu-langgraph
```

```python
from kyvvu_langgraph import KyvvuLangGraphHandler

# kv is a configured Kyvvu client; app is a compiled LangGraph graph.
handler = KyvvuLangGraphHandler(kv)
# app.invoke(input_data, config={"callbacks": [handler]})
```

From a checkout, run the offline example without an account or model key:

```sh
uv run --all-extras --directory frameworks/kyvvu-langgraph python examples/offline.py
```

It loads the manifest bundled in the wheel, allows `read_record`, and blocks
`write_record` before its body runs. Install `kyvvu-langgraph` to run a copied
`examples/offline.py` outside this repository.

A block raises `KyvvuBlockedError`; warnings continue with a Python warning.
An interrupt creates a pending gate without a decision; its unanswered intent is abandoned when the root task closes normally. Resuming
creates a new task, related by `properties.langgraph.thread_id`.

Releases use `LANGGRAPH_VERSION` in `VERSIONS` and `langgraph-v*` tags.
See the [integration guide](https://docs.kyvvu.com/integrations/langgraph/) and
[changelog](https://docs.kyvvu.com/reference/changelog/).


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

A denied gate cannot satisfy a policy that requires
approval, so the protected tool raises before its body runs.

For per-call approval, set `max_steps_since_gate: 1` in the
`step_requires_gate` policy parameters, alongside `gate_kind: human` and the
protected `target_kinds`. Without that bound, a passed gate satisfies later
actions in the same task. The gate's `properties.approved_run_id` identifies the
next captured action's action ID; that property is audit evidence, while the history
bound enforces per-call scope. The completed gate is recorded immediately before
the approved action. Invoke the protected action directly after approval;
request a fresh approval for each subsequent call. This binding relies on the approval being the step directly before its call
in the task's history, so it holds only when approvals and their calls run one
after another. With parallel branches (parallel nodes, `Send` or subgraphs),
another branch's steps can come between them: a correctly approved call may then
be blocked, and an answer to one approval is accepted by another approval with
the same name, question and call. Until the engine can bind a gate to a specific
action, keep approval-protected calls out of parallel branches and give each
approval a distinct name.

LangGraph checkpoints approval answers, so resumption also works with a fresh
handler. Resuming a node replays its code from the beginning, including calls
before later interrupts. Each re-executed call runs and records a new step with
one completed gate immediately before it; the handler does not deduplicate
side effects or trace records across invocations. Keep approval and call order
stable during resumption because LangGraph matches answers by interrupt order.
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
