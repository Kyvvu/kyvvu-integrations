# kyvvu-langchain

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Kyvvu checks each tool call and model call of a LangChain agent against your policies before
the call runs. A blocked call does not run.

There are two ways to add Kyvvu. An agent uses one of the two with the same client, not both.

| Option | Use it for | How to add it |
|---|---|---|
| Middleware | An agent built with `create_agent` | `middleware=[KyvvuMiddleware()]`, once, where the agent is built |
| Callback handler | Any other LangChain code, such as chains and runnables. It also works with `create_agent` | `config={"callbacks": [KyvvuLangChainHandler(kv)]}`, on every call |

## Install

For the middleware:

```sh
pip install "kyvvu-langchain[middleware]"
```

For the callback handler:

```sh
pip install kyvvu-langchain
```

## Middleware

This script runs without an account. A scripted model stands in for a real chat model and
asks for `delete_customer`.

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

## Callback handler

This script also runs without an account. It calls the same scripted model and tool from a
plain runnable, and passes the handler when the runnable is invoked.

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

## What the scripts print

Without a manifest of your own, Kyvvu uses the example manifest of this package and says so
in the log. That manifest requires an approval before a tool deletes something, so both scripts
print these two lines about `delete_customer`, next to the trace of the task:

```text
kyvvu_engine.io.runner INFO policy violation: task=<task-id> step='delete_customer' action=block risk=1.00 (1 violations)
Blocked: Step 'delete_customer' blocked (risk_score=1.00): Deleting needs an approval (manifest Kyvvu example)
```

The tool's body did not run. Set `KV_LOG_LOCATION=trace.jsonl` to write the trace to a file
instead of the screen, and `KV_POLICY_FILE=my-manifest.yaml` to use your own manifest.

## Manifests

A manifest is a file with policies. Without an API key, the integration uses a manifest from its own
package, in `kyvvu_langchain/manifests/`:

| Manifest | Used by default without an API key | What it does |
|---|---|---|
| `example.yaml` | Yes | The same file in every integration, with six policies: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |
| `sql-agent.yaml` | No | For an agent that answers questions from a database. It reads the SQL statement: no `DROP`, no `DELETE` without `WHERE`, and other changes need an approval. |

To use another manifest, give the path of the file. This works in two ways:

```python
kv = Kyvvu(framework="langchain", policy_file="path/to/manifest.yaml")
```

```sh
export KV_POLICY_FILE=path/to/manifest.yaml
```

For a manifest from this package, let Python find the path:

```python
from importlib.resources import files

kv = Kyvvu(framework="langchain", policy_file=str(files("kyvvu_langchain") / "manifests" / "sql-agent.yaml"))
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

template = load("langchain").overlay({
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
kv = Kyvvu(framework="langchain")
handler = KyvvuLangChainHandler(kv, template=template)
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

The graph stops at the question, and continues when you resume it with the answer.
[Human approval](https://docs.kyvvu.com/integrations/langchain/#human-approval) in the docs shows how to resume it. With
`on_block="ask"` on the middleware or the handler, Kyvvu asks by itself before such a call.

## Connect to the platform

Install the CLI with `pip install kyvvu-cli` and run `kyvvu connect` in the project directory.
It writes `KV_API_KEY`, `KV_API_URL` and `KV_AGENT_KEY` to `.env`. Kyvvu reads that file when
Python starts in the same directory, so the code does not read these variables itself.

With the middleware, the code stays the same. `KyvvuMiddleware()` registers the agent when it
is created and uses the policies that the platform has for the agent.

With the callback handler, create the client from the settings and register the agent:

```python
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings

kv = Kyvvu(settings=KyvvuSettings(), framework="langchain")
kv.register_agent(
    name="Customer agent",
    purpose="Looks up and deletes customer records for the support team",
    # The email of a verified member of your workspace; any other value is refused.
    owner_id="you@example.com",
    declared_tools=["delete_customer"],
)
```

Registration assigns no manifest. Assign one to the agent on the platform and run the agent
again.

## More

The [LangChain page of the docs](https://docs.kyvvu.com/integrations/langchain/) covers
approval by a person, recovery after a block, a tool that states its own verb, and the limits
of each option. For a LangGraph graph, install
[kyvvu-langgraph](https://docs.kyvvu.com/integrations/langgraph/) and use its
`KyvvuLangGraphHandler`.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and pip, clone the
repository and run the offline example. The `middleware` extra is for the second example, below:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install "kyvvu-langchain[middleware]"
python frameworks/kyvvu-langchain/examples/offline.py
```

It prints `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`. The manifest
asks for an approval before a tool deletes something, and nobody gives one.
`examples/middleware.py` does the same for a `create_agent` agent with the middleware, and
blocks an email by its recipient.

From a checkout with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-langchain python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-langchain pytest tests/ -q
```

Releases use `LANGCHAIN_VERSION` in the repository's `VERSIONS` file and `langchain-v*` tags.
Changes are recorded in the [changelog](https://docs.kyvvu.com/reference/changelog).
