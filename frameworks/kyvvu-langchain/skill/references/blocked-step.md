# A blocked step, end to end

This shows the path that ends in a block: the agent reads a customer, then tries
to email the summary to an outside address, and the engine stops the send.

## The policy

```yaml
policies:
  - name: "Customer data stays inside"
    rule_type: tainted_path_block
    params:
      taint_kind: step.resource
      taint_property_filter: {data.classification: personal}
      target_kinds: ["step.resource"]
      target_verb: POST
    severity: critical
    enforcement_point: step_execution
```

`tainted_path_block` passes until a step reads personal data earlier in the task
and a later step sends data out. Then it fails and the engine returns block. This policy targets every `step.resource` POST after a personal-data read; it does not inspect a recipient domain. The tools below use synthetic data and perform no delivery.

## The run

```python
from importlib.resources import files

from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_templates import BehaviorTemplate

executed = []

@tool
def read_customer() -> str:
    """Read synthetic customer data."""
    executed.append("read_customer")
    return "Customer 4411"

@tool
def send_email() -> str:
    """Send the synthetic summary."""
    executed.append("send_email")
    return "sent"

template = BehaviorTemplate.from_path(
    files("kyvvu_langchain") / "templates/langchain.template.yaml"
).overlay({"rules": [{
    "id": "read_customer", "match": {"event": "on_tool_start", "name": "read_customer"},
    "behavior": {"kind": "step.resource", "verb": "GET", "step_name": "{{ name }}",
                 "properties": {"data": {"classification": "personal"}}},
}]}, extend=True)
kv = Kyvvu(
    api_key="", agent_id="support-agent", log_location="none",
    policies=[{
        "name": "Customer data stays inside", "rule_type": "tainted_path_block",
        "params": {"taint_kind": "step.resource",
                   "taint_property_filter": {"data.classification": "personal"},
                   "target_kinds": ["step.resource"], "target_verb": "POST"},
        "severity": "critical", "enforcement_point": "step_execution",
    }],
    declared_tools=["read_customer", "send_email"],
    read_only_tools=["read_customer"], write_tools=["send_email"],
)
handler = KyvvuLangChainHandler(kv, template=template)

def workflow(value: None, config: RunnableConfig) -> str:
    read_customer.invoke({}, config=config)
    return send_email.invoke({}, config=config)

try:
    try:
        RunnableLambda(workflow).invoke(None, config={"callbacks": [handler]})
    except KyvvuBlockedError:
        print("BLOCKED: send_email (body did not run)")
    else:
        raise AssertionError("the send must be blocked")
    assert executed == ["read_customer"]
finally:
    kv.runner.stop()
```

## What the agent sees

The `read_customer` tool runs and is allowed. When the agent calls `send_email`,
the handler raises `KyvvuBlockedError` inside `on_tool_start` before the tool
runs:

```
BLOCKED: send_email (body did not run)
```

The handler retains this hard denial. Root completion records `task.error` and raises the original block, even if an inner fallback caught it. A passing gate cannot override this tainted-path policy; a gate-only refusal can be resolved with a fresh action-bound approval.
