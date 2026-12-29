# kyvvu-langgraph

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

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

Start locally, with no account and no API key:

```python
from kyvvu import Kyvvu
from kyvvu_langgraph import KyvvuLangGraphHandler

kv = Kyvvu(framework="langgraph")
handler = KyvvuLangGraphHandler(kv)
# app.invoke(input_data, config={"callbacks": [handler]})
```

This enforces the example manifest in `kyvvu_langgraph` and prints the trace. The client
logs a warning that names the example it uses.
Pass `policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own manifest, as described in
[Manifests](#manifests).

## Manifests

A manifest is a file with policies. Without an API key, the integration uses a manifest from its own
package, in `kyvvu_langgraph/manifests/`:

| Manifest | Used by default without an API key | What it does |
|---|---|---|
| `example.yaml` | Yes | The same file in every integration, with six policies: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |
| `node-permissions.yaml` | No | Only the node `publish` may change something, and only the node `sandbox` may run code. Replace these names with your own nodes. |

To use another manifest, give the path of the file. This works in two ways:

```python
kv = Kyvvu(framework="langgraph", policy_file="path/to/manifest.yaml")
```

```sh
export KV_POLICY_FILE=path/to/manifest.yaml
```

For a manifest from this package, let Python find the path:

```python
from importlib.resources import files

kv = Kyvvu(framework="langgraph", policy_file=str(files("kyvvu_langgraph") / "manifests" / "node-permissions.yaml"))
```

With an API key, the agent uses the manifests that you assign to it on the platform, and none of these
files.

These manifests are examples. They show what Kyvvu can check, and give no guarantee that an agent is
secure. The [Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your
agents did, and lets you change the policies of an agent without changing its code. More examples are in
[Kyvvu/manifests](https://github.com/Kyvvu/manifests).

### Label a tool that reads personal data

The policy on personal data only applies to tools that you label. A rule in the behavior template sets the label:

```python
from kyvvu.templates import load

template = load("langgraph").overlay({
    "format_version": 2,
    "rules": [{
        "id": "customer_data",
        "match": {"event": "on_tool_start", "name_pattern": "^read_customer$"},
        "behavior": {
            "kind": "step.resource", "verb": "GET", "step_name": "{{ name }}",
            "properties": {"data": {"classification": "pii"}},
        },
    }],
}, extend=True)
kv = Kyvvu(framework="langgraph")
handler = KyvvuLangGraphHandler(kv, template=template)
```

After `read_customer`, a tool that sends or creates something is blocked for the rest of the task.

### What a policy can check about a tool

| Tool | Properties |
|---|---|
| Runs a command or code | `command` |
| Works on a file | `target.resource_type: file` and `target.host`, the path |
| Opens a web address | `target.resource_type: url`, `target.host`, the address, and `target.trust: external` |
| Reads or writes a secret file, such as `.env` | also `data.classification: secret` |

The template finds these by the names of the arguments, such as `command`, `file_path`, `path`, `filename` and
`url`. For a tool with other names, or an MCP tool, add a rule like the one above.

### Give an approval

A policy that needs an approval blocks the step until a person has approved in the same task. Ask for the
approval with `handler.approval()` in a LangGraph node, right before the step:

```python
def delete(state, config):
    handler.approval("Delete this customer?")
    return {"value": delete_customer.invoke({"id": state["id"]}, config=config)}
```

The graph stops at the question, and continues when you resume it with the answer. [Below](#checkpointed-human-approval) is how
to resume it.

## Use the platform

To use the platform, install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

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

from kyvvu_langgraph import KyvvuLangGraphHandler

# app is your compiled graph with read_record and write_record tools.
handler = KyvvuLangGraphHandler(kv)
# app.invoke(input_data, config={"callbacks": [handler]})
```

Use this handler for a graph that you build with `StateGraph`.
[`KyvvuMiddleware`](https://docs.kyvvu.com/integrations/langchain/#agent-middleware)
works only for an agent built with `create_agent`. A policy reads a tool's arguments from
a different field in each. For a tool with the argument `command`:

| Integration | Field | Example value |
|---|---|---|
| `KyvvuLangGraphHandler` | `input.input`, all arguments as one text | `{'command': 'ls'}` |
| `KyvvuMiddleware` | `input.command` | `ls` |

From a checkout, run the offline example without an account or model key:

```sh
python frameworks/kyvvu-langgraph/examples/offline.py
```

It loads the manifest bundled in the wheel, allows `read_record`, and blocks
`delete_record` before its body runs. Install `kyvvu-langgraph` to run a copied
`examples/offline.py` outside this repository.

A block raises `KyvvuBlockedError`; warnings continue with a Python warning.
An interrupt creates a pending gate without a decision; its unanswered intent is abandoned when the root task closes normally.
A run that pauses with `interrupt()` keeps its task open. The run that resumes it with `Command(resume=...)` on the same thread continues that task, in the same process and until the task expires, by default after an hour. A resume in another process, with another `Kyvvu` client or after the task expired raises `KyvvuConfigError`.
A callback cannot see a pause from `interrupt_before` or `interrupt_after`. The handler closes the task there, and the run that resumes with `None` opens a new task and logs a warning: policies that look at earlier steps do not see the steps from before the pause. The same holds for a run that is resumed with `None` after an error. Use `interrupt()` when the earlier steps have to count.

`KyvvuLangGraphHandler(kv, on_block="ask")` asks a person before a tool call that is only missing a passed gate; see
[the LangChain guide](https://docs.kyvvu.com/integrations/langchain/#what-happens-on-a-block).

Releases use `LANGGRAPH_VERSION` in `VERSIONS` and `langgraph-v*` tags.
See the [integration guide](https://docs.kyvvu.com/integrations/langgraph/) and
[changelog](https://docs.kyvvu.com/reference/changelog/).


## Checkpointed human approval

For checkpointed human approval, call `handler.approval("Perform this operation?")`
inside an agent node before its protected operation. The framework interrupts first.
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
Put each approval and its protected operation together in a separate
checkpointed node or LangGraph task to avoid replaying that pair.

If a framework recovery path such as `with_fallbacks` catches a hard block, the
handler retains it. When the root run completes, the handler records `task.error`
and raises the original `KyvvuBlockedError` from the root completion callback,
so a normal `invoke()` raises even if an inner fallback produced a result.
`handler.is_blocked` and `handler.blocked_exception` expose the retained block;
they reset when a new root task starts. Recovery outside the root invocation can
still catch that exception; callers must treat the retained block as failure.
The blocked action's body never runs. LangGraph's
`ToolNode(handle_tool_errors=True)` can turn the inner denial into an error
`ToolMessage`; the root completion still records `task.error` and raises.

A block that only needs a passed human gate is not kept. If your code catches it, the
agent can pass the gate and make a new call with its own call ID. If it never does, the
run ends normally with `task.end`, and the blocked step stays in the trace.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langgraph
python frameworks/kyvvu-langgraph/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-langgraph python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-langgraph pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`. The
manifest asks for an approval before a tool deletes something, and nobody gives one. The
example asserts that only the allowed body ran.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.
