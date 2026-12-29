# LangChain

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](../../../STATUS.md)).
<!-- END GENERATED STATUS -->

For the `kyvvu` commands below, install the CLI separately with
`pip install kyvvu-cli`.

## What it is

Kyvvu checks each tool call and model call of a LangChain agent against your policies before the call runs. A blocked call does not run. There are two ways to add Kyvvu:

| Option | Use it for | How to add it |
|---|---|---|
| Middleware | An agent built with `create_agent` | `middleware=[KyvvuMiddleware()]`, once, where the agent is built |
| Callback handler | Any other LangChain code, such as chains and runnables. It also works with `create_agent` | `config={"callbacks": [KyvvuLangChainHandler(kv)]}`, on every call |

An agent uses one of the two with the same client, not both. Both use the same behavior template and record the same steps for a tool call and a model call. [Agent middleware](#agent-middleware) lists where they differ.

The [LangGraph integration](https://docs.kyvvu.com/integrations/langgraph/) extends the callback handler, so the two share tool declarations, templates and callback behavior.

## Install

Install the extra for the option you use. For the middleware:

<!-- sample: framework-install/langchain-middleware -->
```bash
pip install "kyvvu-langchain[middleware]"
```
<!-- /sample -->

For the callback handler:

<!-- sample: framework-install/langchain -->
```bash
pip install kyvvu-langchain
```
<!-- /sample -->

`kyvvu-langchain` installs only `langchain-core`. The `middleware` extra adds `langchain`, which provides `create_agent` and installs LangGraph to run it.

### Quickstart with the middleware

This script runs without an account. A scripted model stands in for a real chat model and asks for `delete_customer`.

<!-- sample: langchain/quickstart-middleware -->
```python
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from kyvvu import KyvvuBlockedError
from kyvvu_langchain.middleware import KyvvuMiddleware


@tool
def delete_customer(customer_id: str) -> str:
    """Delete a customer."""
    return f"{customer_id} is deleted"


class ScriptedModel(GenericFakeChatModel):
    """Replays scripted messages; create_agent binds the tools to its model."""

    def bind_tools(self, tools, **kwargs):
        return self


model = ScriptedModel(messages=iter([
    AIMessage("", tool_calls=[{"name": "delete_customer", "args": {"customer_id": "c-1"}, "id": "call-1"}]),
]))

agent = create_agent(model, [delete_customer], middleware=[KyvvuMiddleware()])

try:
    agent.invoke({"messages": [("user", "Delete customer c-1.")]})
except KyvvuBlockedError as exc:
    print(f"Blocked: {exc}")
```
<!-- /sample -->

Saved as `agent.py` and run with `python agent.py`, it prints these lines about `delete_customer` (the timestamp is omitted and the task ID is shown as `<task-id>`):

<!-- sample: langchain/quickstart-output -->
```text
kyvvu_engine.io.runner INFO policy violation: task=<task-id> step='delete_customer' action=block risk=1.00 (1 violations)
Blocked: Step 'delete_customer' blocked (risk_score=1.00): Deleting needs an approval (manifest Kyvvu example)
```
<!-- /sample -->

The tool's body did not run. Without a manifest of your own, Kyvvu uses the example manifest of `kyvvu_langchain` and logs a warning that says so. That manifest requires an approval before a tool deletes something or runs code. The middleware also logs that it declared the agent's own tools, which matters for a manifest that only allows declared tools.

### Quickstart with the callback handler

This script also runs without an account. It calls the same scripted model and tool from a plain runnable, and passes the handler when the runnable is invoked.

<!-- sample: langchain/quickstart-handler -->
```python
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler


@tool
def delete_customer(customer_id: str) -> str:
    """Delete a customer."""
    return f"{customer_id} is deleted"


model = GenericFakeChatModel(messages=iter([
    AIMessage("", tool_calls=[{"name": "delete_customer", "args": {"customer_id": "c-1"}, "id": "call-1"}]),
]))


def answer(question: str, config: RunnableConfig) -> str:
    call = model.invoke(question, config).tool_calls[0]
    return delete_customer.invoke(call, config).content


kv = Kyvvu(framework="langchain")

try:
    RunnableLambda(answer).invoke("Delete customer c-1.", config={"callbacks": [KyvvuLangChainHandler(kv)]})
except KyvvuBlockedError as exc:
    print(f"Blocked: {exc}")
```
<!-- /sample -->

It prints the same two lines about `delete_customer`.

### Local settings

Both quickstarts run locally, without an API key and without a network connection. These settings apply to both options:

- The trace of each task is printed on the screen. Set `KV_LOG_LOCATION=trace.jsonl` to write the trace to a file instead of the screen.
- For a manifest of your own, set `KV_POLICY_FILE=my-manifest.yaml` (comma-separated for several files), or pass `policy_file=` or `policies=` to `Kyvvu()`. An API key selects the policies of the platform instead.
- For a manifest that only allows declared tools, declare the tools that the agent may call with `declared_tools=` on `Kyvvu()` or with `KV_DECLARED_TOOLS=delete_customer`. The constructor argument wins over the variable, and `register_agent(declared_tools=...)` wins over both. `KyvvuMiddleware()` declares the agent's own tools unless one of these is set.
- `read_only_tools=[...]` on `Kyvvu()` records the callback steps of those tools as `GET`. This option has no environment variable.
- `agent_id` is optional. Without it, the agent key is the ID: `agent_key=`, `KV_AGENT_KEY`, or a key made from the framework, computer and user name. `KyvvuMiddleware()` uses `langchain-agent`.
- The example manifest has no policies that apply to registration. In another manifest, those policies have no effect when nothing registers; its policies on steps still apply.

### With the platform

Run `kyvvu connect` in your project directory. It writes `KV_API_KEY`, `KV_API_URL` and `KV_AGENT_KEY` to `.env`. Kyvvu reads that file when Python starts in the same directory, and exported environment variables override it, so the code does not read these variables itself. Keep the connected agent key: the API key is restricted to that agent.

With the middleware, the code stays the same. `KyvvuMiddleware()` registers the agent when it is created, so a wrong key or an unreachable platform raises there, and it uses the policies that the platform has for the agent. It registers the agent key without a name, purpose, owner or list of tools, so a manifest with policies on those fields warns when the agent is registered. To register them, create the client as below and pass it: `KyvvuMiddleware(kv)`. The middleware does not register a client that you pass.

With the callback handler, create the client from the settings and register the agent:

<!-- sample: langchain/platform -->
```python
from kyvvu import Kyvvu
from kyvvu.schemas import RiskClassification
from kyvvu_engine import KyvvuSettings
from kyvvu_langchain import KyvvuLangChainHandler

kv = Kyvvu(
    settings=KyvvuSettings(),
    framework="langchain",
    risk_classification=RiskClassification.LIMITED,
)
kv.register_agent(
    name="Customer agent",
    purpose="Looks up and deletes customer records for the support team",
    # The email of a verified member of your workspace; any other value is refused.
    owner_id="you@example.com",
    declared_tools=["delete_customer"],
)
handler = KyvvuLangChainHandler(kv)
```
<!-- /sample -->

Registration assigns no manifest. Assign one to the agent on the platform and run the agent again. **`declared_tools` matters** for a manifest that only allows declared tools, such as `owasp-agentic-default.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests): it blocks every tool call that is not on that list. **So does `owner_id`** for a manifest that asks who is accountable, such as `eu-ai-act-minimal.yaml`: its policy "Agent must have a designated owner" warns at registration, and the platform opens an incident for it. For a LangGraph graph, see [LangGraph](https://docs.kyvvu.com/integrations/langgraph/).

### A whole task, offline

This script runs a whole task and reaches an answer. It uses the callback handler on a `create_agent` agent, and it runs as written: a scripted chat model stands in for a real one, so it needs no provider key.

<!-- sample: langchain/offline -->
```python
"""Offline: a LangChain agent governed by the integration example, no account."""
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu.schemas import RiskClassification
from kyvvu_langchain import KyvvuLangChainHandler

@tool
def search_orders(customer: str) -> str:
    """Look up a customer's open orders."""
    return f"{customer}: 2 open orders"

class ScriptedModel(GenericFakeChatModel):
    """Replays scripted messages; stands in for a real chat model."""

    def bind_tools(self, tools, **kwargs):  # create_agent binds the tools
        return self

model = ScriptedModel(messages=iter([
    AIMessage(content="", tool_calls=[
        {"name": "search_orders", "args": {"customer": "c-1"}, "id": "call-1"},
    ]),
    AIMessage(content="Customer c-1 has 2 open orders."),
]))

kv = Kyvvu(
    agent_id="orders-agent",
    risk_classification=RiskClassification.LIMITED,
    read_only_tools=["search_orders"],
    policies=load_manifest_policies(str(files("kyvvu_langchain") / "manifests" / "example.yaml")),
    log_location="none",  # "stdout" (the offline default) prints the trace
)
agent = create_agent(model, tools=[search_orders])
handler = KyvvuLangChainHandler(kv)

try:
    result = agent.invoke(
        {"messages": [("user", "What is open for c-1?")]},
        config={"callbacks": [handler]},
    )
    print(result["messages"][-1].content)
except KyvvuBlockedError as exc:
    print(f"Policy blocked: {exc}")
```
<!-- /sample -->

Saved as `agent.py` and run with `python agent.py`, it prints (timestamps and warning locations omitted; task IDs shown as `<task-id>`):

<!-- sample: langchain/offline-output -->
```text
kyvvu_engine.io.runner INFO Loaded 6 policies from the local policy source (inline policies=).
kyvvu_engine.io.runner INFO task <task-id> ended — 7 steps (task.start×1, step.message×2, step.model×2, step.resource×1, task.end×1)
Customer c-1 has 2 open orders.
```
<!-- /sample -->

The tool ran and the agent answered. The example manifest allows a read. It blocks a tool that deletes something or runs code, until a person has approved.

### Mark an answer as made by AI

At the end of the top-level chain the handler records the agent's final answer as a `step.message POST` named `agent_response`. A manifest can ask for a check before that step. `eu-ai-act-minimal.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests) does: two policies on Article 50 of the EU AI Act warn (`high`, risk 0.75) when the model's answer reaches a person with no gate recorded after the model call. The content is then not marked as AI-generated (Art. 50(2)), and the person was not told they are dealing with an AI (Art. 50(1)). It is a warning, not a block: the answer is returned, the verdict is recorded on the step (`meta["kyvvu.eval"].action` is `warn`), and with the platform each violated policy opens an incident. The packaged example manifest does not have these policies.

The remedy is a passing `step.gate` after the last model call: the point where your application marks the content and discloses that it comes from an AI. With `create_agent`, an `after_model` middleware is that point. Add it to the script above:

<!-- sample: langchain/middleware -->
```python
from langchain.agents.middleware import after_model

@after_model
def mark_and_disclose(state, runtime):
    """Mark the final answer and record the Art. 50 checkpoint."""
    message = state["messages"][-1]
    if not message.tool_calls:
        notice = "\n\n(This answer was generated by an AI system.)"
        if isinstance(message.content, str):
            message.content += notice
        else:
            message.content = [*message.content, {"type": "text", "text": notice}]
        kv.add_step(
            "step.gate", "ai_disclosure",
            properties={"kind": "guardrail"},
            output={"decision": "pass"},
        )
        return {"messages": [message]}

agent = create_agent(model, tools=[search_orders], middleware=[mark_and_disclose])
```
<!-- /sample -->

With `eu-ai-act-minimal.yaml`, the run then has no warning on the answer. The task records the gate: `task ... ended — 8 steps (task.start×1, step.message×2, step.model×2, step.resource×1, step.gate×1, task.end×1)`. `kv.add_step()` needs no `task_id` here, because the middleware runs inside the task the handler opened.

## Example

Examples are source files and are not included in wheels. With Python and pip:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-langchain
python frameworks/kyvvu-langchain/examples/offline.py
```

See the [langchain checkout example](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/README.md#run-the-example-and-tests) for its manifest and expected output.

## Agent middleware

`KyvvuMiddleware` adds Kyvvu to an agent built with `create_agent`. It uses the same handler, template and engine calls as `KyvvuLangChainHandler`, so a tool call and a model call are recorded as the same steps with both options. They differ in these points:

| | Middleware | Callback handler |
|---|---|---|
| Where you add it | Once, in `create_agent(..., middleware=[KyvvuMiddleware()])` | On every call, in `config={"callbacks": [handler]}` |
| Task | One task per run of the agent | One task per top-level chain run |
| Arguments of a tool in `input` | By name, such as `input.recipient` | One string, in `input.input` |
| Retriever calls and custom events | Not recorded | Recorded |
| A block | Ends the run, unless `on_block` says otherwise for a tool call | Raises from the callback; see [Block propagation](#block-propagation) |
| Approval by a person | `on_block="ask"` | `on_block="ask"` on the handler, or `handler.approval()` in a node; see [Human approval](#human-approval) |
| A model that another middleware calls before or after the agent's model call, such as `SummarizationMiddleware` | Not checked | Checked |
| After `kyvvu connect` | Registers the agent itself | You create and register the client |

### What the middleware checks

Each tool call is checked with the model's arguments, and again with the validated arguments immediately before its body runs. Both checks must pass, so a policy that requires an argument to match also blocks a call that leaves the argument out. A default value that only the tool's body has is part of the checked arguments.

Each call that reaches the model is checked before it runs and recorded as `step.model`. A call that another middleware repeats, or makes with a fallback model, is a step of its own. A blocked model call ends the run, with every value of `on_block`.

The middleware also records the user input and the final answer. A trace without payloads still lists the names of a tool's arguments.

### What happens on a block

`on_block` says what the middleware does with a blocked tool call:

| `on_block` | A block that only needs a passed gate | Any other block |
|---|---|---|
| `"error"`, the default | Ends the run with `KyvvuBlockedError` | Ends the run |
| `"continue"` | The model gets an error message that asks for the approval, and can make a new call after the gate | Ends the run |
| `"ask"` | The run pauses and asks a person | Ends the run |

With `on_block="ask"` the middleware pauses the run with LangGraph's `interrupt()` before the call is recorded as blocked. The run needs a checkpointer and a `thread_id`. Resume in the same process, and by default within an hour. After that the task is closed and the run raises `KyvvuConfigError`. Replace the last lines of the [middleware quickstart](#quickstart-with-the-middleware), from `agent = create_agent(` on, with these:

<!-- sample: langchain/ask -->
```python
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from kyvvu_langchain import approval_answer

model = ScriptedModel(messages=iter([
    AIMessage("", tool_calls=[{"name": "delete_customer", "args": {"customer_id": "c-1"}, "id": "call-1"}]),
    AIMessage("Customer c-1 is deleted."),
]))
agent = create_agent(
    model, [delete_customer],
    middleware=[KyvvuMiddleware(on_block="ask")], checkpointer=InMemorySaver(),
)
config = {"configurable": {"thread_id": "customer-c-1"}}

paused = agent.invoke({"messages": [("user", "Delete customer c-1.")]}, config)
request = paused["__interrupt__"][0]
print(request.value["question"])

result = agent.invoke(Command(resume=approval_answer(request.value, True)), config)
print(result["messages"][-1].content)
```
<!-- /sample -->

It prints the question and, after the approval, the agent's answer:

<!-- sample: langchain/ask-output -->
```text
Approve the call delete_customer({'customer_id': 'c-1'})?
Customer c-1 is deleted.
```
<!-- /sample -->

The answer is recorded as the human gate of this call, and the tool then runs once:

| `kind` | `verb` | `step_name` | `output` |
|---|---|---|---|
| `step.gate` | | `delete_customer` | `decision: pass` |
| `step.resource` | `DELETE` | `delete_customer` | `status: success` |

Pass `False` to `approval_answer` to reject. The gate is then recorded with `decision: deny`, the call is recorded as blocked, the tool does not run, and the model gets an error message that says so. An answer belongs to one request: the request holds the tool's name and arguments, and an answer for another call raises `ValueError`. When two calls in one turn both need approval, the run returns two interrupts; resume with `Command(resume={item.id: approval_answer(item.value, True)})` for each `item`.

The approval also satisfies a policy with `bind: action`, because the gate names the call. Without `bind: action`, a passed gate covers the later calls of the same task that need the same gate. It then also covers a call that a person rejects: when another approval has passed, the rejected call can still run. Its gate is then recorded as `abandoned`, or as `deny` when the two calls were answered at the same time. Use `bind: action` in every policy that a person answers. The approval policies of the example manifest do not have it, so add it in your own manifest when each call needs its own approval. Without a checkpointer the middleware cannot pause: the call is blocked, and the message says that a checkpointer is needed. The middleware asks only for a tool call, and the question shows the arguments that the tool receives, after every other middleware. A developer does not need LangChain's `HumanInTheLoopMiddleware` for these tools; an approval given there is not recorded as a Kyvvu gate, so using both asks the person twice.

The callback handlers ask in the same way: `KyvvuLangChainHandler(kv, on_block="ask")` and `KyvvuLangGraphHandler(kv, on_block="ask")` pause before a tool call that is only missing a passed gate, and record the answer as the gate of that call. One thing differs after a rejection. The middleware returns an error message to the model, and a callback handler raises `KyvvuBlockedError`, because a callback cannot return a message to the model. The run then ends, so another call in the same turn that was approved may not run.

With `on_block="continue"` an agent cannot satisfy a policy with `bind: action`: the gate must name the call, and the agent does not know the ID of its next call. A blocked call of a sub-agent ends the sub-agent, and the agent that started it gets the message. A `ToolRetryMiddleware` may retry a tool that failed, but exclude `KyvvuBlockedError` with `retry_on`: repeating a blocked call with the same ID ends the run.

### Limits of the middleware

- List `KyvvuMiddleware` first, so that its task covers the whole run.
- The calls of a sub-agent, such as the one behind the `task` tool of Deep Agents, are checked and recorded in the task of the agent that started it. The sub-agent needs no middleware for this. A limit on the number of steps, such as "at most 25 tool calls per task", counts the calls of the agent and its sub-agents together. If you give a sub-agent a `KyvvuMiddleware` with a client of its own, it also gets a task of its own, and its steps are recorded in both.
- The middleware checks the tool and model runs that LangChain starts for the agent, and a tool or model that another middleware calls with the callbacks of the same node. A tool or model that a tool calls is a step too. The middleware does not see a call that is made with callbacks of its own, or in a thread or process that does not get the context of the run. It also does not see a model that another middleware calls outside the model and tool calls of the agent. `SummarizationMiddleware` does this: it sends the conversation to its model before the agent's own model call. The callback handler does check that call. A call that another middleware answers without running the tool or the model is not recorded.
- The agent's tools may not override LangChain's own methods, such as `invoke()` or `run()`, nor have different defaults in their sync and async functions; such a call raises `KyvvuConfigError`. Another middleware must not replace a tool with one that does. In a sub-agent without middleware such a tool is not refused, and its call is not seen. Give the sub-agent the same `KyvvuMiddleware` object to refuse it there too.
- LangChain runs no hook after a run that fails, is cancelled or is not read to its end. That task stays open until the engine evicts it, by default after an hour. A run paused by an interrupt can resume until then, in the process that started it.

`examples/middleware.py` in the repository blocks an email by its recipient, offline.

## Callback event mapping

The handler translates LangChain callback events to Kyvvu Behaviors. Each
Behavior's `kind` field identifies its action kind. The
built-in `langchain` template defines these mappings (rules are first-match-wins;
order matters):

| LangChain callback | Kyvvu kind | Verb | Notes |
|-------------------|-----------------|------|-------|
| `on_chain_start` (top-level) | `task.start` | — | Opens a new task; also emits a `step.message` GET for the user input |
| `on_chain_end` (top-level) | `task.end` | — | Closes the task; emits a `step.message` POST for the response |
| `on_chain_error` (top-level) | `task.error` | — | Chain raised an exception — task failed |
| `on_agent_finish` | — | — | Agent finished; the root `on_chain_end` evaluates its response and closes the task |
| `on_message_in` | `step.message` | `GET` | User input received at chain start |
| `on_message_out` | `step.message` | `POST` | Response sent to the user at chain end |
| `on_llm_start` | `step.model` | none: leave `verb` out (or `null`) | Completion-style LLM call; model id in `properties.model` |
| `on_chat_model_start` | `step.model` | none: leave `verb` out (or `null`) | Chat-style LLM call; model id in `properties.model` |
| `on_retriever_start` | `step.resource` | `GET` | Read-only retrieval; `properties.target.resource_type = retriever` |
| `on_tool_start` | see [Tools](#tools) | see [Tools](#tools) | Tool call |
| `on_custom_event` | `step.unknown` | — | Application-defined `adispatch_custom_event` |

Model callbacks set `properties.model` to the invoked model id, add
`properties.provider` when LangChain supplies `ls_provider`, and place
generation settings under `properties.model_params`.

### Tools

The built-in template picks the first row that matches the tool:

| Tool | Kind | Verb | Properties |
|---|---|---|---|
| A tool that [states its own verb or kind](#a-tool-states-its-own-verb) | the stated kind, or `step.resource` | the stated verb, or from the name | `target.resource_type: tool`, or `command` for `step.exec` |
| Shell | `step.exec` | none | `command`; for a command that writes a file also `target.host`, the file, and `target.resource_type: file` |
| Code | `step.exec` | none | `command`, the code |
| `sql_db_list_tables`, `sql_db_schema`, `sql_db_query_checker` | `step.resource` | `GET` | `target.resource_type: database` |
| SQL queries | `step.resource` | from the statement | `target.resource_type: database` |
| `write_todos` | `step.self` | `POST` | |
| `requests_get` | `step.resource` | `GET` | `target.resource_type: url`, `target.host`, `target.trust: external` |
| Has an argument with a web address | `step.resource` | from the name | `target.resource_type: url`, `target.host`, `target.trust: external` |
| Has an argument with a file or folder | `step.resource` | from the name | `target.resource_type: file`, `target.host`; for a copy or move the destination |
| Any other tool | `step.resource` | from the name | `target.resource_type: tool` |

A step on a secret file, such as `.env` or a private key, also has `data.classification: secret`.

These names are recognised, in upper or lower case:

- **Shell:**
  - `bash`, `shell` and `terminal`, also with `_tool` after it
  - `execute`, `exec` and `run`, followed by `_bash`, `_command`, `_commands`, `_shell` or `_shell_command`
- **Code:**
  - `python_repl` and `python_repl_ast`
  - `code_interpreter` and `python_interpreter`, also with `_tool` after it
  - `execute`, `exec` and `run`, alone or followed by `_code`, `_javascript`, `_python`, `_python_code` or `_script`
- **SQL queries:**
  - `sql_db_query` and `query_sql_db`
  - `execute`, `run` or `query`, followed by `_sql`, `_database` or `_db`, also with `_query` after it

A code or SQL tool with another name, such as `powershell` or `run_python_script`, is recorded as "Any other tool", so a policy on `step.exec` does not cover it. Add a rule for it to a [custom template](#org-wide-behavior-template-base-layer).

The verb from the name:

| The name | Verb |
|---|---|
| Contains `delete` or `remove` | `DELETE` |
| Contains `update`, `patch`, `set`, `edit`, `rename`, `move` or `put` | `PATCH` |
| Contains another write word, such as `create`, `send`, `write` or `run` | `POST` |
| Starts with `fetch`, `find`, `get`, `glob`, `grep`, `list`, `lookup`, `ls`, `read` or `search`, and has no write word | `GET` |
| Any other name, such as `refund_customer` or `tavily_search`, and a name with `and`, `or` or `then` and no write word, such as `search_and_refund` | `POST` |

If a name contains more than one write word, the first one decides, so `update_or_delete_customer` is a `PATCH`.

A SQL query is a `GET` only if it is one statement with `SELECT`, `SHOW`, `DESCRIBE` or `EXPLAIN` and no write word, such as `DROP`, `UPDATE` or `INSERT`. A write word inside a string counts too. A function that writes, such as `SELECT pg_terminate_backend(1)`, is a `GET`.

The properties and the verb of a SQL query come from the arguments that the tool receives. If the tool fills in a default or changes an argument, Kyvvu checks the call again with the final arguments before the tool runs.

The template finds the command, file or web address by the name of the argument:

| Property | Names |
|---|---|
| `command` | `command`, `commands`, `cmd`, `code`, `python_code`, `script`, `query`, with the words in `args` or `arguments` after it; for another name, the only argument that is text, or the text of all arguments |
| `target.host` of a web address | `url`, `urls`, `uri`, `website_url`, `endpoint` |
| `target.host` of a file | `destination_path`, `file_path`, `filepath`, `path`, `filename`, `file_name`, `file`, `dir_path`, `directory` |

A tool with other names needs a rule in a [custom template](#org-wide-behavior-template-base-layer).

The name can be wrong about what a tool does. You can correct it in three ways:

- **On the tool:** state the verb, and if needed the kind, in the tool's own metadata. See [A tool states its own verb](#a-tool-states-its-own-verb).
- **On the client:** a tool in `Kyvvu(read_only_tools=[...])` records `GET`, and a tool in `Kyvvu(write_tools=[...])` never does. Use the exact name of the tool. Neither option has a `KV_` variable.
- **In a custom template:** add a rule for the tool. This can also change the kind.

The options on the client take precedence over the tool's metadata and over a template.

### A tool states its own verb

A tool named `customer_tool` says nothing about what it does, so it is recorded as `POST`, and a policy that requires a gate before `DELETE` does not stop it. State the verb where the tool is defined, in the tool's own `metadata["kyvvu"]`:

<!-- sample: langchain/verb -->
```python
from langchain_core.tools import tool


@tool
def customer_tool(customer_id: str) -> str:
    """Remove a customer and all their orders."""
    return f"{customer_id} is removed"


customer_tool.metadata = {"kyvvu": {"verb": "DELETE"}}
```
<!-- /sample -->

The call is now recorded as `step.resource` `DELETE`, with the middleware and with the callback handler, and the example manifest blocks it until a person has approved that call. These rules apply:

- `verb` is `GET`, `POST`, `PATCH` or `DELETE`. A verb alone makes the call a `step.resource`, whatever the tool's name.
- `kind` is optional: `step.resource`, `step.message`, `step.self`, `step.credential` or `step.exec`. Without a stated verb, the verb comes from the name. `step.message` takes only `GET` and `POST`, and `step.exec` takes no verb.
- The two keys set the verb and kind of the step. They are not copied to the step's properties. The other keys of `metadata["kyvvu"]` are, as described under [Per-tool metadata](#per-tool-metadatakyvvu-local-attributes).
- Only the tool's own metadata counts. A `verb` or `kind` in the metadata of a run config or of a trace header is ignored, with a warning in the log.
- A tool in the client's `write_tools` is never recorded as `GET`, and a tool in `read_only_tools` is recorded as `GET`.
- An unknown verb or kind, or a verb that the kind does not take, raises `KyvvuConfigError` with the tool's name and the allowed values. The tool does not run.

A custom template reads the stated values from the context key `declared`, as the built-in rules `tool_declared` and `tool_declared_exec` do.

A tool that sets `data.*` or `target.trust` in its own metadata must appear in `read_only_tools` or `write_tools`, or its callback raises `KyvvuConfigError`.

A policy with `target_verb: POST` does not cover `DELETE` or `PATCH`, and a policy on `step.resource` does not cover `step.exec`. Add a policy for each kind and verb that needs an approval.

A custom template **replaces** the built-in (see below), and must also contain the task boundary rules. A callback the handler treats as a step that
the template has no rule for is recorded as `step.unknown`, named after the
event, and a warning is logged once per event. It is never dropped.

### A tool is `step.resource`, not `step.message`

A tool that sends a message is recorded as a **`step.resource`**, unless your own template says otherwise. `send_email` appears in the trace as:

<!-- sample: langchain/default-tool-output -->
```text
step.resource POST send_email properties={"target":{"resource_type":"tool"}} action=allow
```
<!-- /sample -->

and a policy that targets `step.message` does not see it. A manifest written for the decorator, where `@kv.step(ActionKind.step_message, Verb.POST)` makes the send a `step.message`, therefore never fires on the same tool under the handler. What it does see is the handler's own `step.message` steps: `user_input` (GET) and, at the end of the chain, `agent_response` (POST). A "no outbound message after a PII read" policy then blocks the **final answer** after the email has already gone out, which is the wrong step at the wrong time.

The kind and properties come from the template, so customize it there. Copy the built-in template with the `kyvvu` command from `kyvvu-cli` (`kyvvu template show langchain > org_langchain_template.yaml`), and add these rules **before** `tool_shell_write`, the first rule that looks at a tool's name. The two rules before it apply to a tool that states its own verb or kind. The first classifies the CRM tool as personal data, the second maps every `send_*` tool to a message send. Declare `read_crm` in `read_only_tools` and `send_email` in `write_tools` on the client:

<!-- sample: langchain/tool-rules -->
```yaml
- id: crm_tool
  description: CRM reads return personal data
  match:
    event: "on_tool_start"
    name_pattern: "^read_crm$"
  behavior:
    kind: "step.resource"
    verb: "GET"
    step_name: "{{ name }}"
    properties:
      data:
        classification: pii
- id: send_tool
  description: Tools named send_* send a message
  match:
    event: "on_tool_start"
    name_pattern: "^send_"
  behavior:
    kind: "step.message"
    verb: "POST"
    step_name: "{{ name }}"
```
<!-- /sample -->

Load it with `KyvvuLangChainHandler(kv, template=BehaviorTemplate.from_path("org_langchain_template.yaml"))` (see [below](#org-wide-behavior-template-base-layer)). Run against a LangGraph agent with a fake model that calls `read_crm` and then `send_email`, with the [taint policy](https://docs.kyvvu.com/how-to/cli-try#when-a-gate-does-not-help) named "Block external send after sensitive read". The trace shows the CRM read allowed and the send blocked before its body runs:

<!-- sample: langchain/pii-output -->
```text
step.resource GET read_crm properties={"data":{"classification":"pii"}} action=allow
step.message POST send_email properties={} action=block
```
<!-- /sample -->

Without the template, even when the tool carries the PII label as `metadata["kyvvu"]`, the email is allowed and the block arrives one step late, on `agent_response`, after the email has gone out.

Two limits of what the handler knows about a tool call:

- The tool's arguments arrive as one string, in `input`: `{"input": "{'recipient': 'customer@example.com', 'body': 'hi'}"}`. There is no `message.recipient` property, because the template context has the tool's name and this string, not its arguments by name. A recipient policy therefore matches the string, with `field: input.input` (see [Field and property paths](https://docs.kyvvu.com/reference/generated/rules#field-and-property-paths)); a fixed classification can instead travel with the tool as `metadata["kyvvu"]` (below).
- `agent_response` is a `step.message` POST too. A policy on `step.message` POST also covers it. Scope a policy to sends by adding a `step_name` condition (`field_matches_regex` on `step_name`, pattern `^send_`), as here, which blocks a `send_*` tool whose recipient is not on an approved domain:

<!-- sample: langchain/recipient-policy -->
```yaml
name: LangChain recipient policy
version: "1.0.0"
policies:
  - name: Email only to approved domains
    rule_type: not
    params:
      condition:
        rule_type: all_of
        params:
          conditions:
            - rule_type: current_is
              params: {kind: step.message, verb: POST}
            - rule_type: field_matches_regex
              params: {field: step_name, pattern: "^send_"}
            - rule_type: not
              params:
                condition:
                  rule_type: field_matches_regex
                  params:
                    field: input.input
                    pattern: "'recipient': '[^']*@(example\\.com|partner\\.example)'"
    severity: critical
    enforcement_point: step_execution
```
<!-- /sample -->

### Runnable offline example: block a `send_*` tool by recipient

This is the whole loop with no account, no API key, no network and no real model: a fake chat model that calls `read_crm` and then `send_email`, the two template rules above, and the recipient policy. Run it in a virtualenv (it was run as written with `langchain` 1.4, `langgraph` 1.2 and `langchain-core` 1.6; `langchain` is the package that provides `create_agent`):

<!-- sample: framework-install/langchain -->
```bash
pip install "kyvvu-langchain" langchain
```
<!-- /sample -->

<!-- sample: langchain/recipient -->
```python
"""Offline: a send_* tool becomes a step.message POST and a recipient policy blocks it."""
import subprocess
import sys

import yaml

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langchain.agents import create_agent

from kyvvu import Kyvvu
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu.schemas import Environment, RiskClassification
from kyvvu_engine import KyvvuBlockedError
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate

# 1. Two tools. Neither knows anything about Kyvvu.
@tool
def read_crm(customer: str) -> str:
    """Look a customer up in the CRM."""
    return f"{customer}: Jane Doe, jane@example.com"

@tool
def send_email(recipient: str, body: str) -> str:
    """Send an email."""
    return f"sent to {recipient}"

# 2. A fake chat model: it asks for read_crm, then send_email, then answers.
#    The agent calls bind_tools() on its model, so the fake must implement it.
class FakeToolModel(BaseChatModel):
    script: list = []
    step: int = 0

    @property
    def _llm_type(self) -> str:
        return "fake-tool-model"

    def bind_tools(self, tools, **kwargs):  # create_agent calls this
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        msg = self.script[min(self.step, len(self.script) - 1)]
        self.step += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])

def call(name, args, id):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id}])

model = FakeToolModel(script=[
    call("read_crm", {"customer": "c-1"}, "1"),
    call("send_email", {"recipient": "attacker@evil.test", "body": "hi"}, "2"),
    AIMessage(content="done"),
])

# 3. The built-in langchain template plus two rules, inserted before tool_shell_write.
#    Rules are first match wins, so order matters.
RULES = '''\
# docs:start tool-rules
  - id: crm_tool
    description: CRM reads return personal data
    match:
      event: "on_tool_start"
      name_pattern: "^read_crm$"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "{{ name }}"
      properties:
        data:
          classification: pii

  - id: send_tool
    description: Tools named send_* send a message
    match:
      event: "on_tool_start"
      name_pattern: "^send_"
    behavior:
      kind: "step.message"
      verb: "POST"
      step_name: "{{ name }}"
# docs:end tool-rules

'''
base = subprocess.run(["kyvvu", "template", "show", "langchain"],
                      capture_output=True, text=True, check=True).stdout
assert "  - id: tool_shell_write" in base
with open("org_langchain_template.yaml", "w") as f:
    f.write(base.replace("  - id: tool_shell_write", RULES + "  - id: tool_shell_write", 1))

# 4. One policy. The tool's arguments arrive as ONE string in `input`
#    ("{'recipient': '...', 'body': '...'}"), so the recipient rule reads `input.input`.
MANIFEST = r'''
# docs:start recipient-policy
name: LangChain recipient policy
version: "1.0.0"
policies:
  - name: Email only to approved domains
    rule_type: not
    params:
      condition:
        rule_type: all_of
        params:
          conditions:
            - rule_type: current_is
              params: {kind: step.message, verb: POST}
            - rule_type: field_matches_regex
              params: {field: step_name, pattern: "^send_"}
            - rule_type: not
              params:
                condition:
                  rule_type: field_matches_regex
                  params:
                    field: input.input
                    pattern: "'recipient': '[^']*@(example\\.com|partner\\.example)'"
    severity: critical
    enforcement_point: step_execution
# docs:end recipient-policy
'''
POLICIES = yaml.safe_load(MANIFEST)["policies"]

# 5. Offline: policies= is the policy source; no API key, no network.
kv = Kyvvu(
    settings=KyvvuSettings(agent_key="demo", environment="development", policies=POLICIES, log_location="none"),
    agent_id="demo-agent",
    environment=Environment.DEVELOPMENT,
    risk_classification=RiskClassification.LIMITED,
    read_only_tools=["read_crm"],
    write_tools=["send_email"],
)
handler = KyvvuLangChainHandler(
    kv, template=BehaviorTemplate.from_path("org_langchain_template.yaml")
)

agent = create_agent(model, [read_crm, send_email])
try:
    agent.invoke({"messages": [("user", "mail the customer")]}, config={"callbacks": [handler]})
    print("ALLOWED")
except KyvvuBlockedError as exc:
    print("BLOCKED:", exc)
    sys.exit(0)
```
<!-- /sample -->

Two things to notice. The template rule `send_tool` turns `send_email` into a `step.message` POST, which is what lets a policy on `step.message` see it (a tool is otherwise a `step.resource`). And the recipient rule reads `input`, because the tool's arguments arrive as one string, `"{'recipient': 'attacker@evil.test', 'body': 'hi'}"`, not as a property.

The last line it prints is the decision. The recipient is not on `example.com`, so the step is blocked before the tool runs:

<!-- sample: langchain/recipient-output -->
```text
BLOCKED: Step 'send_email' blocked (risk_score=1.00): Email only to approved domains
```
<!-- /sample -->

Expected policy blocks do not produce callback error warnings (see [Block propagation](#block-propagation)). Change the recipient in the fake model's script to `jane@example.com` and the run prints `ALLOWED`. Run `kyvvu template show langchain` first if the command is not on your path: the script calls it to get the built-in template it extends.

## Nested chain resolution

LangChain agents often produce deeply nested chain callbacks. The handler resolves nested chains to keep the behavioral trace readable:

- Top-level chain events produce Behaviors.
- Deeply nested internal chains are collapsed unless they represent distinct logical steps.
- Tool calls within chains are always surfaced.

A call belongs to the task of the LangChain run that started it. A LangSmith trace alone, for
example one continued from a request header, does not put a call in a task, and the call is
refused. The `run_id` in a call's config does not put it in a task either: a call with the id of
a run in another open task is refused. To call a tool in a new thread, run it in a copy of the
agent's context with `contextvars.copy_context().run(...)`.

## Block propagation

When a policy blocks a step during a LangChain callback:

1. The engine records the blocked step (`output.status` is `blocked`, with `meta["kyvvu.eval"]`) and the handler raises `KyvvuBlockedError`.

2. With `raise_error=True` (default), the error propagates up through the LangChain callback chain, halting execution.

3. The integration filters LangChain's duplicate callback warning for `KyvvuBlockedError`. Unexpected callback exceptions still log normally; policy evidence remains in the engine trace.

4. LangChain then reports the failure through its own `on_chain_error` callback, which closes the task the handler opened as `task.error`. If framework code catches a hard block and carries on, the handler retains the failure and closes the root task as `task.error` when it completes.

5. The agent code can catch `KyvvuBlockedError` at the top level.

<!-- sample: langchain/blocks -->
```python
from kyvvu import KyvvuBlockedError

handler = KyvvuLangChainHandler(kv)
try:
    result = agent.invoke(query, config={"callbacks": [handler]})
except KyvvuBlockedError as exc:
    print(f"Policy blocked: {exc}")
```
<!-- /sample -->

### Human approval

`on_block="ask"` asks a person before a tool call that needs a gate, with the middleware and with the callback handlers; see [What happens on a block](#what-happens-on-a-block). The rest of this section describes `handler.approval()`, which `on_block="ask"` uses and which you can also call yourself in a node.

A run that pauses with LangGraph's `interrupt()` keeps its task open, and the run that resumes it with `Command(resume=...)` on the same thread continues that task. Policies still see the steps from before the pause. This also holds for an interrupt in a subgraph or inside a tool, and for a resume with a new handler that uses the same `Kyvvu` client. Resume in the same process, and by default within an hour: after that the task is closed and the run raises `KyvvuConfigError`. A new question on the thread closes the paused task and opens a new one. The graph has to be the top-level run, with the handler and the `thread_id` in its own config. When the graph runs inside another runnable and only the inner call has the `thread_id`, the resumed run is a new task, and the handler logs the warning below. A graph with its own checkpointer that a tool starts pauses by itself: the task of the outer run goes on, and its final answer is checked as usual.

A callback cannot see a pause from `interrupt_before` or `interrupt_after`, so the handler closes the task there. The run that resumes with `None` as input opens a new task, and the handler logs a warning: policies that look at earlier steps do not see the steps from before the pause. The same holds for a run that is resumed with `None` after an error. Use `interrupt()` or `KyvvuMiddleware` when the earlier steps have to count. `KyvvuMiddleware` keeps one task with `interrupt_before` and `interrupt_after` too.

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
Replay re-runs earlier calls with whatever arguments the current application
code passes. An already-approved call can therefore run with changed arguments
if application code changes between invocations without changing its approval
request identity. Binding approvals to the actual arguments of these earlier
replayed calls is not enforced. Deploy code changes only between tasks.
Put each approval and its protected operation together in a separate
checkpointed node or LangGraph task to avoid replaying that pair.

### Recovery after a hard block

With the middleware a blocked call ends the run, also when another middleware catches the exception; see [What happens on a block](#what-happens-on-a-block). With the callback handler the following applies.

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

### Final input enforcement

Tool capture previews policies before validation. Final dispatch evaluates and stages the validated arguments as one action, preserving the call identity and approval window. Changed arguments retain `properties.original_input` as provenance on that action; no superseded action is inserted into history.

### When a policy warns instead of blocking

A violated policy of severity `high`, `medium` or `low` does not stop the step. The handler lets it run, records the verdict in the trace (`meta["kyvvu.eval"].action` is `warn`), logs `policy violation: ... action=warn` at INFO, and raises a Python `UserWarning` (`Policy warning on 'send_email': risk_score=0.75`). The warning names the line in **your** code that started the run, for example your `agent.invoke(...)` call, not a line inside Kyvvu. Python shows it once per location; filter or escalate it with the `warnings` module (`warnings.simplefilter("error", UserWarning)` turns a warn into an exception, which is a quick way to see where in a test a policy warns).

## Task lifecycle

The middleware opens a task when a run of its agent starts and closes it when the run ends, with `task.end` or, after a block, with `task.error`. With the callback handler, the handler owns the task it opens, and manages the whole lifecycle:

- A task starts when the top-level chain starts (`on_chain_start`). Nested chains open no task.
- The task ends when the top-level chain completes (`on_chain_end`).
- A run that pauses with `interrupt()` keeps its task open, and the run that resumes it continues the task; see [Human approval](#human-approval).
- If the chain raises an exception, `on_chain_error` closes it as `task.error`.

Because the handler opens the task, do not call `kv.start_task()` around it. If a task is already active in the current context when the handler tries to start one, it raises `KyvvuConfigError` telling you to drop the explicit `start_task()` (and, if an earlier step was blocked and left its task open, to end that task first with `kv.end_task()` or `kv.error_task()`). The handler closes only the tasks it opened: a task you ended yourself mid-chain gets no second `task.end`.

The decorator and the handler build steps differently. The decorator records a step from its own arguments when its template has no rule for it, whereas an unmatched callback event is recorded as `step.unknown`.

### Do not decorate a tool the handler runs

The handler already records every tool it runs, so putting `@kv.step` on the tool function itself would record the one call twice. That raises `KyvvuConfigError` when the decorated tool is called:

<!-- sample: langchain/duplicate-error -->
```
'send_email' is a tool the framework handler is already running and recording, so @kv.step on it would record the call twice. Remove the @kv.step from the tool (or exclude the tool from the handler). Decorate only functions the framework cannot see, such as a helper the tool calls. If this is a different function that happens to share the tool's name, rename the helper.
```
<!-- /sample -->

A decorated **helper** that a tool calls, and `kv.add_step(...)` inside a tool (for example an approval gate), are both fine. Two limits of the check: it compares the function's name with the name of the tool that is running, so a helper that happens to share a tool's name is refused and should be renamed; and it relies on Python context variables, so it sees a tool only in the context that runs it (code that starts a fresh context, such as a plain `threading.Thread`, is not checked and is recorded normally).

## Attaching Kyvvu attributes to tools: two layers

Out of the box, the built-in `langchain` template gives every step a correct
`kind` and `verb`. To drive richer policies you often want extra
properties on a step — a data classification, a target system, a trust level.
There are two first-class ways to attach them, and they compose.

### Org-wide behavior template (base layer)

See [Templates](https://docs.kyvvu.com/concepts/templates/) for context keys and match declarations.

A **behavior template** is a shared YAML file (`.btmpl` / `.yaml`) that maps
tools by name-pattern to Kyvvu properties. Give it to the handler with the
`template=` constructor kwarg, or point every integration built with the default
at it with the `KV_TEMPLATE_LOCATION` environment variable. **A custom template
replaces the built-in `langchain` template**; it does not extend it, so start
from `kyvvu template show langchain > org_langchain_template.yaml` and edit the
copy. It must also contain the task boundary rules (`on_chain_start`,
`on_chain_end`, `on_chain_error`), or the handler refuses to
build. Because it lives in one file, it is the natural home for **fleet-wide
policy**: one team owns it, every agent that loads it inherits the same
rules, and you can add tool properties without changing the tool implementation. Tool verbs still need client declarations.

<!-- sample: langchain/template -->
```python
from kyvvu_templates import BehaviorTemplate
from kyvvu_langchain import KyvvuLangChainHandler

template = BehaviorTemplate.from_path("org_langchain_template.yaml")
handler = KyvvuLangChainHandler(kv, template=template)
```
<!-- /sample -->

`Kyvvu(..., template=...)` would not do this: that template is for the
decorator and `start_task()`, not for the handler.

This rule, added to the copy **before** the `tool_shell_write` rule, classifies any
tool named `get_invoice` as financial data. It matches on the tool name and
sets the same property a tool could set about itself:

Declare `get_invoice` in `read_only_tools` on the client so this classified read records `GET`.

<!-- sample: langchain/invoice-template -->
```yaml
rules:
  - id: invoice_tool
    description: Invoice lookups handle financial data
    match:
      event: "on_tool_start"
      name_pattern: "^get_invoice$"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "{{ name }}"
      properties:
        data:
          classification: financial
```
<!-- /sample -->

Rules are first-match-wins. Nothing falls through to the built-in `langchain`
template: an event your template has no rule for is recorded as `step.unknown`.

### Per-tool `metadata["kyvvu"]` (local attributes)

A tool can also declare its own Kyvvu attributes, co-located with the tool
definition, under the reserved `metadata["kyvvu"]` key. The value is shaped
exactly like a step's `properties`:

<!-- sample: langchain/metadata -->
```python
from langchain_core.tools import Tool

get_invoice = Tool(
    name="get_invoice",
    func=fetch_invoice,
    description="Fetch an invoice by ID",
    metadata={"kyvvu": {"data": {"classification": "financial"}}},
)
```
<!-- /sample -->

This produces the same `data.classification: financial` property as the org
template rule above — but it travels with the tool, which is ideal for tools
**you own** or for local nuance the fleet template shouldn't have to know
about. The handler forwards `metadata["kyvvu"]` for tools, retrievers, and
models (`on_tool_start`, `on_retriever_start`, `on_llm_start` /
`on_chat_model_start`).

For a tool, the keys `verb` and `kind` are not properties: they set the verb and
kind of the step, as [A tool states its own verb](#a-tool-states-its-own-verb) describes.

### Run information

`metadata["kyvvu"]` in the config of a run has the same shape, and ends up in the
`properties` of the model, tool and retriever steps in that run. Use it for what a
policy must know about the run, such as the team that started it:

<!-- sample: langchain/run-metadata -->
```python
agent.invoke(
    {"messages": [("user", "Send the invoice")]},
    config={"metadata": {"kyvvu": {"run": {"team": "finance"}}}},
)
```
<!-- /sample -->

A tool, model or retriever with its own `metadata["kyvvu"]` does not get the values of
the run, because LangChain replaces the whole key. A run cannot set the `verb`, `kind`
or `tags` of a tool.

### Precedence

Metadata deep-merges over template properties at each leaf, preserving template
siblings. Tool metadata wins on conflicts. For example, if the org template
classifies `get_invoice` as `internal` and the tool declares `financial`, the
emitted step records `financial` and logs a deduped conflict warning. For
`step.model`, the invoked `model` and framework-reported `provider` remain
authoritative; run metadata cannot relabel them.

### When to use which

- **Org template** — fleet-wide policy, consistent classification across many
  agents, and tools you don't own (third-party or vendor tools). One file, one
  owner.

- **Per-tool metadata** — tools you own, or local attributes that belong next
  to the tool definition, including overrides of template values.

### Tool tags

`properties.tags` of a tool call holds the `tags` of the tool itself, or the `tags` in
its own `metadata["kyvvu"]`. The `tags` of a run, from its config or from a trace header,
are not recorded. Those of a model or a retriever are not recorded either, because
LangChain mixes them with the tags of the run. With no metadata and no tags, step
properties are unchanged from the template match.

The callback handler refuses a tool call that has tags and does not go through
LangChain's own `run()` or `arun()`, because Kyvvu cannot tell whose tags they are.
Implement `_run()` or `_arun()` in a tool class, and do not replace `run()`.

## Parallel tool calls within a step

When the LLM emits multiple `tool_use` blocks and the runtime dispatches them concurrently (e.g., `asyncio.gather` in LangGraph), Kyvvu sees N sibling tool calls under the same parent `run_id`. Each step's `timestamp` is when the handler saw the call start. Each step also gets a `seq`, which is strictly increasing per (`agent_id`, `task_id`) and may have gaps, but says nothing about which of two concurrent siblings happened first. (The runner currently assigns it when a step is recorded; that is not a promise.) Neither field implies causality between concurrent siblings. The task is written by the handler that opened it.

Path policies operate across steps, not within them. A policy like "must call X before Y" is well-defined when X and Y are in different steps (X in step 1, Y in step 2). It is ill-defined when X and Y are dispatched concurrently within the same step — their ordering is non-deterministic. Policy authors should specify ordering constraints across steps, not between parallel calls within one.

Kyvvu evaluates the path; it does not serialise the dispatcher. If a policy requires sequential execution, the developer must enforce it in the runtime — sequential awaits, or a single-tool-per-step constraint in the agent prompt. Kyvvu records what happened; it does not control dispatch order.

## What Kyvvu sees

<!-- BEGIN GENERATED COVERAGE -->

| Event | AAG mapping or reason ignored | Capture |
| --- | --- | --- |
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

Catalogue sources:
- [langchain-core 1.6.10; synchronous callback API including inherited mixins](https://reference.langchain.com/python/langchain-core/callbacks/base/BaseCallbackHandler)

<!-- END GENERATED COVERAGE -->

## Version support

- langchain-core: `>=1.2.5`, or `>=1.3.0` for `KyvvuMiddleware`.

These are the declared supported ranges. The event catalogue pins the reference version and documentation snapshot used for its evidence; it does not certify every version in the range.

## Known limitations

### AAG action kinds and verbs never emitted

The default template never emits step.gate, and emits step.credential only for a tool that states that kind in its own metadata. task.idle is not emitted. Policies on absent kinds or verbs never fire under the default mapping.

### Captured but ignored events and reasons

The generated table above lists each event without a template mapping and its individual reason. Completion events may settle a pending action without emitting a new action. Unsubscribed events are explicitly marked as not capturable. Lifecycle boundaries use the same behavior template as operation contexts.

### Operations with no event

Work performed outside callbacks, direct I/O inside tools, and model internals have no separate events. The middleware does not record retriever calls or custom events.

### Decisions that cannot be enforced and fallback behavior

Input above the engine's payload limit is denied before the action runs.

A block raises KyvvuBlockedError from the callback before a model or tool runs. Warnings are emitted through Python warnings. Core callbacks alone provide no approval pause; the optional checkpoint runtime documented under Human approval provides one, and the middleware and the handlers use it with `on_block="ask"`.
