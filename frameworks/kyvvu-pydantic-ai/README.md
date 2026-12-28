# kyvvu-pydantic-ai

<!-- BEGIN GENERATED STATUS -->
Status: **contributed** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

Policy enforcement for Pydantic AI runs, model requests and function tools.

`kyvvu-pydantic-ai` is not yet released on PyPI. Install it from source with
`pip install "kyvvu-pydantic-ai @ git+https://github.com/Kyvvu/kyvvu-integrations.git#subdirectory=frameworks/kyvvu-pydantic-ai"`,
then add `KyvvuCapability()` to `Agent(capabilities=[capability])`. Without an API key it
enforces the packaged example manifest and logs a warning that says so. Pass
`policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own.
Call `capability.close()` after its runs.
A supplied `runner=` remains owned by the application.

## Manifests

| Manifest in `kyvvu_pydantic_ai/manifests/` | Used by default without an API key | What it does |
|---|---|---|
| `example.yaml` | Yes | Six policies that every integration ships: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |

To use another one, give the path of the file with `KyvvuCapability(policy_file="path/to/manifest.yaml")`
or `KV_POLICY_FILE`. With an API key, the agent uses the manifests that you assign on the platform.

This is an example. It shows what Kyvvu can check, and gives no guarantee that an agent is secure. The
[Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your agents did, and lets you change the
policies of an agent without changing its code. More examples are in
[Kyvvu/manifests](https://github.com/Kyvvu/manifests).

**Give an approval.** Pydantic AI hands you a call that needs an approval as a `DeferredToolRequests`, so
add it to the output types. Run the agent again with the answer:

```python
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults

agent = Agent(model, output_type=[str, DeferredToolRequests], capabilities=[capability])
result = agent.run_sync("Delete customer 1")
if isinstance(result.output, DeferredToolRequests):
    answers = {call.tool_call_id: input(f"Run {call.tool_name}? ") == "yes" for call in result.output.approvals}
    result = agent.run_sync(
        message_history=result.all_messages(), deferred_tool_results=DeferredToolResults(approvals=answers),
    )
```

Without `DeferredToolRequests` among the output types, Pydantic AI raises a `UserError` for such a call. The
tool does not run in that case either.

**Label a tool that reads personal data.** The policy on personal data only applies to tools that you label.
Copy the packaged [behavior template](kyvvu_pydantic_ai/templates/pydantic-ai.template.yaml), add a rule
before `tool-code`, and pass the file with `template_path=`:

```yaml
  - id: customer-data
    match: {event: wrap_tool_execute, name_pattern: "^read_customer$"}
    behavior:
      kind: step.resource
      verb: GET
      step_name: "{{ name }}"
      input: {$expr: "raw['args']"}
      properties:
        data: {classification: pii}
        tool_call_id: {$expr: "raw['call']['tool_call_id']"}
        call_id: {$expr: "raw['call']['tool_call_id']"}
      output: {$expr: "{'result': raw['result']} if 'result' in raw else ({'error': raw['error']} if 'error' in raw else None)"}
```

## Run the example

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install ./frameworks/kyvvu-pydantic-ai
python frameworks/kyvvu-pydantic-ai/examples/offline.py
```

For workspace contributors, run the deterministic example from the repository root:

```sh
uv run --no-sync --directory frameworks/kyvvu-pydantic-ai python examples/offline.py
```

It prints `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`. The example
disables trace export with `log_location="none"`; supply a file path to keep a trace.
Local mode requires no credentials or network. For platform configuration,
run `kyvvu connect` in the project directory, then start Python there.
Use `KyvvuSettings()` from `kyvvu_engine` to read the project's `.env`, and pass
its `api_key`, `api_url` and `agent_key` explicitly to `Config`. See the
[platform example](docs/index.md#with-the-platform), then call `register(config)`
and assign policies on the platform.
Registration assigns no manifest. The engine owns all platform calls and traces.

See [the integration guide](docs/index.md) for coverage, native tool approval,
version support and limitations, and [event evidence](events/README.md) for the
reviewed upstream catalogue and capture procedure. See [the agent skill](skill/SKILL.md)
for a complete offline probe. Custom templates are loaded with `template_path=`;
classification belongs entirely in the packaged format-2 template.

```sh
uv run --no-sync --directory frameworks/kyvvu-pydantic-ai pytest tests/ -q
```

[Documentation](https://docs.kyvvu.com/)

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.
