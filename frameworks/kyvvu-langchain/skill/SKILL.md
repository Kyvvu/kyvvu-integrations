---
name: langchain
description: "Add Kyvvu to a LangChain agent with Kyvvu's callback handler, so every tool call is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a LangChain agent with Kyvvu. For a LangGraph agent, use the kyvvu-langgraph skill instead."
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

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For LangChain, Kyvvu is a callback handler that you pass where the agent is invoked. The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does. For a LangGraph agent, use the `kyvvu-langgraph` skill instead.

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-langchain==2.0.1
```

## 2. Connect

Create the `Kyvvu` client, create the handler, and pass the handler wherever the agent is invoked.

Create the client with an explicit local `agent_id`, no API key and the packaged example manifest, as in the probe. The first run needs no account and sends nothing to Kyvvu.

Pass the handler at the point where the agent runs through `config={"callbacks": [handler]}`, as in the probe.

The handler opens a task when the run starts and ends it when the run finishes, so one `invoke` is one task. Each tool call and model call in that run becomes a step that the engine checks before it runs.

For a LangGraph graph, use the `kyvvu-langgraph` skill and its `KyvvuLangGraphHandler` instead.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/.

## 3. Tools

The LangChain template maps each tool call to an AAG step. By default a tool call becomes a `step.resource`; the engine checks it against the policies before LangChain runs the tool. To see the current mapping:

```text
kyvvu template show langchain
```

A policy often depends on what a tool does. If a tool reads personal data, say so, so a policy can act on it. Add a rule for that tool before `tool_default` in a copy of the bundled template, then pass the complete template to the handler:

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

Declare classified tools in `read_only_tools` or `write_tools` on the client. A tool in `read_only_tools` records `GET` and a tool in `write_tools` never does. A tool can also state its own verb with `metadata={"kyvvu": {"verb": "DELETE"}}`. For other tools the built-in template derives the kind and verb from the tool's name, and records code and shell tools as `step.exec`. Check in the trace that each tool has the kind and verb you expect.

See [references/custom-template.md](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/skill/references/custom-template.md) for loading a custom template and for template loading and match fields.

## 4. Show a blocked step

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key.

```python
"""Real LangChain tools, no model or network: block an undeclared tool."""
from importlib.resources import files

from langchain_core.tools import tool
from langchain_core.runnables import RunnableConfig, RunnableLambda

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

def run() -> list[str]:
    executed: list[str] = []

    @tool
    def read_record() -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool
    def read_payroll() -> str:
        """Read payroll."""
        executed.append("read_payroll")
        return "payroll"

    client = Kyvvu(
        framework="langchain",
        api_key="", agent_id="offline-langchain", log_location="none",
        policy_file=str(files("kyvvu_langchain") / "manifests/example.yaml"),
        declared_tools=["read_record"],
    )
    handler = KyvvuLangChainHandler(client)
    def workflow(value: None, config: RunnableConfig) -> str:
        read_record.invoke({}, config=config)
        return read_payroll.invoke({}, config=config)

    try:
        try:
            RunnableLambda(workflow).invoke(None, config={"callbacks": [handler]})
        except KyvvuBlockedError:
            print("ALLOWED: read_record")
            print("BLOCKED: read_payroll (body did not run)")
        else:
            raise AssertionError("the example manifest must block the undeclared tool")
        if executed != ["read_record"]:
            raise AssertionError(f"unexpected tool execution: {executed}")
    finally:
        client.runner.stop()
    return executed

if __name__ == "__main__":
    run()
```

With a policy that blocks sending personal data to an outside address, make the agent read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the handler raises `KyvvuBlockedError` inside `on_tool_start`.

See the [langchain integration](https://docs.kyvvu.com/integrations/langchain/#human-approval) for approval, block recovery and input enforcement.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe works with the integration alone.

See the [langchain example](https://docs.kyvvu.com/integrations/langchain/#example) and confirm one step was blocked with the policy that blocked it.
