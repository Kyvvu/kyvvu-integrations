# kyvvu-langchain

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


LangChain callback handler for Kyvvu.

Releases use `LANGCHAIN_VERSION` in the repository's `VERSIONS` file and
`langchain-v*` tags. Changes are recorded in [CHANGELOG.md](https://docs.kyvvu.com/reference/changelog).

```sh
pip install kyvvu-langchain
```

Start locally, with no account and no API key:

```python
from kyvvu import Kyvvu
from kyvvu_langchain import KyvvuLangChainHandler

kv = Kyvvu(framework="langchain", declared_tools=["search"])
handler = KyvvuLangChainHandler(kv)
# Pass handler through config={"callbacks": [handler]} when invoking a chain.
```

This enforces the example manifest in `kyvvu_langchain` and prints the trace. The client
logs a warning that names the example it uses.
Pass `policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own manifest.

To use the platform, install the CLI separately with `pip install kyvvu-cli`, then run
`kyvvu connect` in your project directory. After it writes `.env`, start Python
from that directory. `KyvvuSettings()` reads `KV_API_KEY`, `KV_API_URL`,
`KV_AGENT_KEY` and `KV_ENVIRONMENT` from the project's `.env`; exported
environment variables override the file. Keep the connected agent key: the API
key is restricted to that agent.

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu_langchain import KyvvuLangChainHandler

kv = Kyvvu(settings=KyvvuSettings())
kv.register_agent(
    name="Finance Agent",
    purpose="Stock ticker lookup and portfolio analysis for internal use",
    owner_id="ai-governance@example.com",
    declared_tools=["search"],
)
# Declare the actual tool names your chain uses above.
handler = KyvvuLangChainHandler(kv)
# Pass handler through config={"callbacks": [handler]} when invoking a chain.
```

For LangGraph, install [kyvvu-langgraph](https://docs.kyvvu.com/integrations/langgraph/)
and use `from kyvvu_langgraph import KyvvuLangGraphHandler`.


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
Install `kyvvu-langchain[approval]` to include the LangGraph approval runtime.
Plain LangChain callbacks have no interrupt/resume approval path; `handler.approval()`
requires a LangGraph node and uses the same token-answer contract in both packages.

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

## Agent middleware

For an agent built with `create_agent`, add one middleware instead of passing a
handler on every call. Install it with `pip install "kyvvu-langchain[middleware]"`.

```python
from langchain.agents import create_agent
from kyvvu_langchain.middleware import KyvvuMiddleware

agent = create_agent(model, tools, middleware=[KyvvuMiddleware()])
```

Without an account, `KyvvuMiddleware()` runs locally. It reads `KV_POLICY_FILE`, or uses
the packaged example manifest. After `kyvvu connect` the same line registers the agent when
the middleware is created and uses the policies of the platform. In both cases it declares
the agent's own tools with a warning unless `KV_DECLARED_TOOLS` lists them. To use your own
client, pass it: `KyvvuMiddleware(kv)`. The middleware never registers a client that you pass.

Each tool call is checked with the model's arguments, and again with the validated
arguments immediately before its body runs. Both checks must pass, so a policy that
requires an argument to match also blocks a call that leaves the argument out. A
policy reads an argument by name, for example `field: input.recipient`; the callback
handler records all arguments as one string in `input.input`. A blocked call raises
`KyvvuBlockedError`, which ends the run.

`KyvvuMiddleware(kv, on_block="continue")` lets the agent continue after a blocked tool call
that only needs a passed human gate. The model gets an error message that asks for the
approval, and can then make a new call. Every other block still ends the run. To let a
sub-agent pass its own gate, set `on_block="continue"` on its middleware too. An agent cannot
satisfy a policy with `bind: action` this way: the gate must name the call, and the agent does
not know the ID of its next call. A `ToolRetryMiddleware` may retry a tool that failed, but
exclude `KyvvuBlockedError` with `retry_on`: repeating a blocked call with the same ID ends the run.

An approval through LangChain's `HumanInTheLoopMiddleware` is not recorded as a Kyvvu
gate. A policy that requires a gate still blocks the call after a person has approved it.

List `KyvvuMiddleware` first, so that its task covers the whole run, and use a separate
instance for each agent. A sub-agent needs an instance with a client of its own. The
middleware checks the tool runs that LangChain starts for the agent. It does not see a
tool that another tool calls in its own body, or that another middleware invokes with
callbacks of its own. A call that another middleware answers without running the tool is
not recorded. The agent's tools may not override LangChain's own methods, such as
`invoke()` or `run()`, nor have different defaults in their sync and async functions;
such a call raises `KyvvuConfigError`. Another middleware must not replace a tool with
one that does.

The middleware records the user input, model calls, tool calls and final answer. Each call
that reaches the model is checked before it runs and recorded as `step.model`, also a call that
another middleware repeats or makes with a fallback model. A blocked model call ends the run.
Use the middleware or the callback handler with a client, not both. A trace without payloads still lists argument names.
The example manifest warns on every final answer. LangChain runs no hook after a run
that fails, is cancelled or is not read to its end; that task stays open until the
engine evicts it, by default after an hour. A run paused by an interrupt can resume
until then, in the process that started it.
`examples/middleware.py` blocks an email by its recipient, offline.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langchain
python frameworks/kyvvu-langchain/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-langchain python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-langchain pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: read_payroll (body did not run)`. Only
`read_record` is declared; the manifest blocks the undeclared tool. The example asserts
that only the allowed body ran.

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `read_payroll` before its body runs. Only the allowed operation appears in the returned execution list.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.
