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

Expect `ALLOWED: read_record` and `BLOCKED: read_payroll (body did not run)`. Only
`read_record` is declared; the manifest blocks the undeclared tool. The example asserts
that only the allowed body ran.
