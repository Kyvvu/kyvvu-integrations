# kyvvu-crewai

<!-- BEGIN GENERATED STATUS -->
Status: **verified** ([suite results](https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md)).
<!-- END GENERATED STATUS -->

Examples are source files in this repository. Run `git clone https://github.com/Kyvvu/kyvvu-integrations.git`
and use the cloned workspace for the example commands below.

The offline example in `examples/` runs with the packaged manifest and
shows an allowed step and a blocked step. `integration.yaml` declares supported
versions. `docs/index.md` documents the integration and its generated event
coverage; `events/` holds the test evidence. `skill/` reserves the coding-agent skill.


CrewAI event listener and policy enforcement for Kyvvu.

Releases use `CREWAI_VERSION` in the repository's `VERSIONS` file and
`crewai-v*` tags. Changes are recorded in [CHANGELOG.md](https://docs.kyvvu.com/reference/changelog).

```sh
pip install kyvvu-crewai
```

Start locally, with no account and no API key:

```python
from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(framework="crewai", read_only_tools=["search_web"])
listener = KyvvuCrewAIListener(kv)
result = listener.kickoff(crew)
```

This enforces the example manifest in `kyvvu_crewai` and prints the trace. The client
logs a warning that names the example it uses.
Pass `policy_file="manifest.yaml"` or set `KV_POLICY_FILE` to use your own manifest, as described in
[Manifests](#manifests).

## Manifests

A manifest is a file with policies. Without an API key, the integration uses a manifest from its own
package, in `kyvvu_crewai/manifests/`:

| Manifest | Used by default without an API key | What it does |
|---|---|---|
| `example.yaml` | Yes | The same file in every integration, with six policies: deleting and running code need an approval, no sending after reading personal data, at most 25 tool calls and 25 model calls, and a warning on steps that Kyvvu does not recognise. |

To use another manifest, give the path of the file. This works in two ways:

```python
kv = Kyvvu(framework="crewai", policy_file="path/to/manifest.yaml")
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

The policy on personal data only applies to tools that you label. A rule in the behavior template sets the label:

```python
from kyvvu.templates import load

template = load("crewai").overlay({
    "format_version": 2,
    "rules": [{
        "id": "customer_data",
        "match": {"event": "tool_usage_started", "name_pattern": "^read_customer$"},
        "behavior": {
            "kind": "step.resource", "verb": "GET", "step_name": "{{ name }}",
            "properties": {"data": {"classification": "pii"}},
        },
    }],
}, extend=True)
kv = Kyvvu(framework="crewai")
listener = KyvvuCrewAIListener(kv, template=template)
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
approval in a CrewAI hook, before the listener checks the call:

```python
from crewai.hooks import register_before_tool_call_hook

def approve_deletion(context):
    if context.tool_name == "delete_customer":
        listener.approval(context, "Delete this customer?", name="approve_deletion")

register_before_tool_call_hook(approve_deletion)  # register it before you create the listener
listener = KyvvuCrewAIListener(kv)
```

CrewAI asks the question on the console. Only the answer `approve` counts.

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
from kyvvu_crewai import KyvvuCrewAIListener

kv = Kyvvu(settings=KyvvuSettings())
kv.register_agent(
    name="Research Crew",
    purpose="Researches public sources and drafts briefings on AI governance",
    owner_id="ai-governance@example.com",
    declared_tools=["search_web"],
)
# Declare the actual tool names your crew uses above.
listener = KyvvuCrewAIListener(kv)
result = listener.kickoff(crew)
```

Code CrewAI runs during a kickoff (a task guardrail, a task callback, a tool) can
record a gate in that kickoff's task with `listener.gate()`. Some manifests ask for one, such as
`eu-ai-act-minimal.yaml` in [Kyvvu/manifests](https://github.com/Kyvvu/manifests): it warns when an
answer goes out before the crew marked it as made by AI:

```python
def disclose(output):
    listener.gate("ai_disclosure", kind="guardrail", decision="pass")
    return True, output

task = Task(description="...", expected_output="...", agent=writer, guardrail=disclose)
```

A `deny` decision is recorded, not enforced: return `(False, "reason")` from the
guardrail as well for CrewAI to retry or stop. See
[the CrewAI guide](https://docs.kyvvu.com/integrations/crewai#recording-a-gate-from-inside-the-crew).

The workspace lock records the tested CrewAI release; the declared range starts at 1.15.21.
This package requires Python 3.11 through 3.13: CrewAI does not support 3.14
yet.

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. CrewAI hook contexts keep approvals
separate even when asynchronous tasks ask identical questions.

A tool call that only needs a passed human gate does not end the run: the model reads that
the call needs an approval, and can make a new call after it. See
[the CrewAI guide](https://docs.kyvvu.com/integrations/crewai#when-a-tool-call-only-needs-an-approval).

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.

## Run the example and tests

The examples are source files and are not included in wheels. With Python and
pip, clone the repository and run the offline example (no uv or test extras needed):

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python -m pip install kyvvu-crewai
python frameworks/kyvvu-crewai/examples/offline.py
```

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-crewai python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-crewai pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: delete_record (body did not run)`. The manifest
asks for an approval before a tool deletes something, and nobody gives one. The example
asserts that only the allowed body ran.

The example loads a manifest shipped inside the integration package. It runs offline with no account, allows `read_record`, and blocks `delete_record` before its body runs. Only the allowed operation appears in the returned execution list.
