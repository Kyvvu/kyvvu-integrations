<a id="kyvvu-python-client"></a>

# Kyvvu decorator integration

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


Enforce policies before your Python agent acts, and record the decisions in its
audit trail. Kyvvu maps agent events to behaviors, evaluates them against the
task's history, and allows, warns, or blocks each step.
Each behavior's `kind` identifies its action, such as a model call, resource
access, or decision gate.

## Quickstart

Install the `kyvvu` command and run the bundled offline trial. The trial needs no
account or API key:

```bash
uv tool install kyvvu-cli --with kyvvu    # or: pip install kyvvu-cli kyvvu
kyvvu try
```

Install this package, the decorator integration, in your agent's project:

```bash
pip install kyvvu    # or: uv add kyvvu
```

Create the agent workspace first, then connect it to the platform.
`kyvvu connect` signs you in, creates the API key and writes `.env` in that workspace:

```bash
kyvvu init my-agent
cd my-agent
kyvvu connect
python agent.py
```

The [first-agent guide](https://docs.kyvvu.com/getting-started/first-agent)
explains credentials, tool declarations, task boundaries, and the resulting
warnings and blocks. To expose the engine over HTTP, use `kyvvu-serve` from
`kyvvu-engine[serve]` (`pip install "kyvvu-engine[serve]"`) and follow the
[local-server guide](https://docs.kyvvu.com/cli/serve).

## Manifests

A manifest is a file with policies. Without an API key, the integration uses a manifest from its own
package, in `kyvvu/manifests/`:

| Manifest | Used by default without an API key | What it does |
|---|---|---|
| `example.yaml` | Yes | The same file in every integration, with six policies: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |

To use another manifest, give the path of the file. This works in two ways:

```python
kv = Kyvvu(policy_file="path/to/manifest.yaml")
```

```sh
export KV_POLICY_FILE=path/to/manifest.yaml
```

With an API key, the agent uses the manifests that you assign to it on the platform, and none of these
files.

These manifests are examples. They show what Kyvvu can check, and give no guarantee that an agent is
secure. The [Kyvvu platform](https://docs.kyvvu.com/) has maintained manifests, shows what all your
agents did, and lets you change the policies of an agent without changing its code. More examples are in
[Kyvvu/manifests](https://github.com/Kyvvu/manifests).

### Label a tool that reads personal data

The policy on personal data only applies to tools that you label. Set the label
where you decorate the function:

```python
from kyvvu import Kyvvu

kv = Kyvvu()

@kv.step(kind="step.resource", verb="GET", properties={"data": {"classification": "pii"}})
def read_customer(customer_id: str) -> str:
    return f"record of {customer_id}"

kv.start_task()  # steps run inside a task
read_customer("c-1")
kv.end_task()
```

After `read_customer`, a tool (`step.resource`) that sends or creates something is blocked for the rest of the task. To label
functions in one place, use a rule in a [behavior template](https://docs.kyvvu.com/concepts/templates).

### Give an approval

A policy that needs an approval blocks the step until a person has approved in the same task. An approval is
a step of its own, and it passes when the function returns:

```python
from kyvvu import GateDenied, Kyvvu

kv = Kyvvu()

@kv.step(kind="step.resource", verb="DELETE")
def delete_customer(customer_id: str) -> None:
    print(f"Deleted {customer_id}")

@kv.step(kind="step.gate")
def approve_deletion(customer_id: str) -> None:
    if input(f"Delete {customer_id}? (yes/no) ") != "yes":
        raise GateDenied("not approved")

kv.start_task()  # the approval and the delete belong to the same task
approve_deletion("c-1")
delete_customer("c-1")
kv.end_task()
```

## Choose an integration

| Agent | Package and import | Guide |
| --- | --- | --- |
| Custom Python functions | `kyvvu`, `from kyvvu import Kyvvu` | [Decorator integration](https://docs.kyvvu.com/integrations/decorator) |
| LangChain | `kyvvu-langchain`, `kyvvu_langchain` | [LangChain](https://docs.kyvvu.com/integrations/langchain) |
| LangGraph | `kyvvu-langgraph`, `kyvvu_langgraph` | [LangGraph](https://docs.kyvvu.com/integrations/langgraph/) |
| CrewAI | `kyvvu-crewai`, `kyvvu_crewai` | [CrewAI](https://docs.kyvvu.com/integrations/crewai) |
| Pydantic AI | `kyvvu-pydantic-ai`, `kyvvu_pydantic_ai` | [Pydantic AI](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-pydantic-ai/README.md) |
| Claude Code | `kyvvu-claude`, `kyvvu_claude` | [Claude Code](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-claude/README.md) |
| OWASP Agent Control Standard | `kyvvu-acs`, `kyvvu_acs` | [ACS](https://github.com/Kyvvu/kyvvu-integrations/blob/main/harnesses/kyvvu-acs/README.md) |
| Other languages | `kyvvu-serve`, HTTP | [REST integration](https://docs.kyvvu.com/integrations/rest-api) |

Use `agent_version=` and `framework=` on `Kyvvu(...)` to identify the `Kyvvu` client in
its task trace. The [configuration reference](https://docs.kyvvu.com/deployment/configuration)
and [task guide](https://docs.kyvvu.com/concepts/tasks) describe settings,
explicit task selection, and lifecycle rules. For programmatic recording, see
[add_step](https://docs.kyvvu.com/reference/add-step); for matching and extending
events, see [behavior templates](https://docs.kyvvu.com/concepts/templates).

## Documentation and support

Run `kyvvu docs` for the documentation matching each installed package, or
`kyvvu explain step_requires_gate` for an installed rule's contract. Validate a
local manifest offline with `kyvvu manifest validate policies.yaml`.

- [Documentation](https://docs.kyvvu.com/)
- [CLI guides](https://docs.kyvvu.com/cli/init)
- [Interface stability](https://docs.kyvvu.com/reference/stability)
- [Changelog](https://docs.kyvvu.com/reference/changelog)
- [Trace export and provenance](https://docs.kyvvu.com/reference/trace-export)
- [Report an issue](https://github.com/Kyvvu/kyvvu-integrations/issues)

The Python client and its runtime dependency `kyvvu-engine` are licensed under
the Apache License 2.0. See [licensing](https://docs.kyvvu.com/reference/licensing).

Kyvvu guarantees that the callable it directly wraps receives exactly the
arguments it evaluated. Transformers inside that callable are part of the
governed body. Place Kyvvu innermost relative to input transformers, including
`validate_call`. A declared `call_id` may be used only once per task; reuse
denies the invocation. Calls without a declared ID receive a unique ID.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu
python frameworks/kyvvu-decorator/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-decorator python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-decorator pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`. The manifest
asks for an approval before a tool deletes something, and nobody gives one. The example
asserts that only the allowed body ran.
