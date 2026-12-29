---
name: langchain
description: "Add Kyvvu to a LangChain agent with Kyvvu's middleware or callback handler, so every tool call and model call is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a LangChain agent with Kyvvu. For a LangGraph agent, use the kyvvu-langgraph skill instead."
kind: framework
framework: LangChain
recognition:
  dependencies:
  - langchain
  - langchain-core
  imports:
  - langchain_core
  patterns:
  - Runnable
  - '@tool'
  - callbacks
---

# Add Kyvvu to a LangChain agent

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does. For a LangGraph graph, use the `kyvvu-langgraph` skill instead.

## 1. Choose the option

There are two ways to add Kyvvu to LangChain code. Use this table to choose one:

| Option | Use it for | How to add it |
|---|---|---|
| Middleware | An agent built with `create_agent` | `middleware=[KyvvuMiddleware()]`, once, where the agent is built |
| Callback handler | Any other LangChain code, such as chains and runnables. It also works with `create_agent` | `config={"callbacks": [KyvvuLangChainHandler(kv)]}`, on every call |

Follow the way the project already builds its agent. Do not rewrite a chain into `create_agent` to use the middleware. An agent uses one of the two with the same client, not both.

## 2. Install

Install the integration and the CLI in the project environment, with the package manager that the project uses. The lock file shows which one that is. The setup rules use `kyvvu docs`, `kyvvu explain`, `kyvvu manifest validate` and `kyvvu try`, and these commands come with the CLI.

| Option | With `uv` | With `pip` |
|---|---|---|
| Middleware | `uv pip install "kyvvu-langchain[middleware]==2.1.0" kyvvu-cli` | `pip install "kyvvu-langchain[middleware]==2.1.0" kyvvu-cli` |
| Callback handler | `uv pip install kyvvu-langchain==2.1.0 kyvvu-cli` | `pip install kyvvu-langchain==2.1.0 kyvvu-cli` |

The probe in section 5 needs only the integration:

```sh
uv pip install kyvvu-langchain==2.1.0
```

## 3. Add Kyvvu

The first run needs no account and sends nothing to Kyvvu.

For the middleware, import `KyvvuMiddleware` from `kyvvu_langchain.middleware` and add it where the agent is built: `create_agent(model, tools, middleware=[KyvvuMiddleware()])`. List it first if the agent has other middleware. `KyvvuMiddleware()` creates the client itself. Without an API key it uses the packaged example manifest and declares the agent's own tools. One run of the agent is one task.

For the callback handler, create one client with the names of the tools that the agent may call, `Kyvvu(framework="langchain", declared_tools=[...])`, and pass `config={"callbacks": [KyvvuLangChainHandler(kv)]}` wherever the chain or agent is invoked. The handler opens a task when a top-level run starts and ends it when the run finishes, so one `invoke` is one task.

With both options, each tool call and model call in a run becomes a step that the engine checks before it runs.

Never put an API key in source code, prompts, traces or committed files. Use an `.env.example` with the variable names and a private `.env`. The names are `KV_API_KEY`, `KV_API_URL` and `KV_AGENT_KEY`. `kyvvu connect` writes them to `.env` and Kyvvu reads them from that file, so the code should not read them with `os.environ`.

## 4. Tools

The LangChain template maps each tool call to an AAG step. By default a tool call becomes a `step.resource`; the engine checks it against the policies before LangChain runs the tool. To see the current mapping:

```text
kyvvu template show langchain
```

A policy often depends on what a tool does. If a tool reads personal data, say so, so a policy can act on it. Add a rule for that tool before `tool_code`, the first rule that looks at a tool's name, in a copy of the bundled template, then pass the complete template to the handler or the middleware as `template=`:

```yaml
# Rule to prepend inside the copied template's rules list
- id: read_customer
  match:
    event: on_tool_start
    name_pattern: "^read_customer$"
  behavior:
    kind: step.resource
    verb: GET
    step_name: "{{ name }}"
    properties:
      data:
        classification: personal
```

Declare classified tools in `read_only_tools` or `write_tools` on the client. A tool in `read_only_tools` records `GET` and a tool in `write_tools` never does. For other tools the built-in template derives the kind and verb from the tool's name, and records code and shell tools as `step.exec`. If a tool's name does not say what the tool does, state the verb in the tool's own metadata, for example `customer_tool.metadata = {"kyvvu": {"verb": "DELETE"}}`. Check in the trace that each tool has the kind and verb you expect.

See [references/custom-template.md](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/skill/references/custom-template.md) for loading a custom template and for template loading and match fields.

## 5. Show a blocked step

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key. It uses the callback handler, which works without `langchain`.

```python
"""Real LangChain tools, no model or network: the example manifest blocks a destructive call."""
from importlib.resources import files

from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler


def run() -> list[str]:
    executed: list[str] = []

    @tool
    def lookup_customer(customer_id: str) -> str:
        """Look up a customer."""
        executed.append("lookup_customer")
        return f"{customer_id}: 2 open orders"

    @tool
    def delete_customer(customer_id: str) -> str:
        """Delete a customer."""
        executed.append("delete_customer")
        return f"{customer_id} is deleted"

    client = Kyvvu(
        framework="langchain",
        api_key="", agent_id="offline-langchain", log_location="none",
        policy_file=str(files("kyvvu_langchain") / "manifests/example.yaml"),
        declared_tools=["lookup_customer", "delete_customer"],
    )
    handler = KyvvuLangChainHandler(client)

    def workflow(customer_id: str, config: RunnableConfig) -> str:
        lookup_customer.invoke({"customer_id": customer_id}, config=config)
        return delete_customer.invoke({"customer_id": customer_id}, config=config)

    try:
        try:
            RunnableLambda(workflow).invoke("c-1", config={"callbacks": [handler]})
        except KyvvuBlockedError as exc:
            print("ALLOWED: lookup_customer")
            print(f"BLOCKED: {exc.step_name} (body did not run)")
        else:
            raise AssertionError("the example manifest must block the destructive call")
        if executed != ["lookup_customer"]:
            raise AssertionError(f"unexpected tool execution: {executed}")
    finally:
        client.runner.stop()
    return executed


if __name__ == "__main__":
    run()
```

The example manifest requires an approval before a destructive call, so `delete_customer` is blocked before its body runs. Then run the project's own agent with the option from section 1 and make it call a tool that deletes something. With the middleware, a blocked call raises `KyvvuBlockedError` from `agent.invoke`. With the callback handler, the handler raises it inside `on_tool_start`.

See the [langchain integration](https://docs.kyvvu.com/integrations/langchain/#human-approval) for approval, block recovery and input enforcement. `KyvvuMiddleware(on_block="ask")` asks a person to approve such a call, and so does `KyvvuLangChainHandler(kv, on_block="ask")`; see [what happens on a block](https://docs.kyvvu.com/integrations/langchain/#what-happens-on-a-block).

## 6. Check

Run `kyvvu doctor` in the same environment. The offline probe works with the integration alone.

Policies load when the first task starts, not when the client is created. Check a run's output for `Loaded N policies from the local policy source`, and confirm that one step was blocked with the policy that blocked it. See the [langchain example](https://docs.kyvvu.com/integrations/langchain/#example).

## 7. Connect to the platform

Do this after the local run shows a blocked step.

1. Run `kyvvu connect` in the project directory. It gets the API key and writes `KV_API_KEY`, `KV_API_URL` and `KV_AGENT_KEY` to `.env`; see https://docs.kyvvu.com/getting-started/connect/.
2. Remove a local `policy_file`, `policies`, `agent_id` or `api_key=""` if the code passes one to `Kyvvu()`. An argument in the code outranks `.env`, so with one of these the agent stays local.
3. With the middleware, change nothing else: `KyvvuMiddleware()` registers the agent when it is created. With the callback handler, create the client as `Kyvvu(settings=KyvvuSettings(), framework="langchain")`, with `KyvvuSettings` imported from `kyvvu_engine`, and call `kv.register_agent(name=..., purpose=..., owner_id=..., declared_tools=[...])` once before the first run. `owner_id` is the email of a verified member of the workspace; any other value is refused.
4. Assign a manifest to the agent on the platform. Registration assigns none.
5. Run the agent again. The output shows `Policies loaded: N policies` with the policies of the assigned manifest.

See [With the platform](https://docs.kyvvu.com/integrations/langchain/#with-the-platform) for the complete code.
