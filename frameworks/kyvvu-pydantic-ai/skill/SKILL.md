---
name: pydantic-ai
description: Add Kyvvu policy enforcement to Pydantic AI agents.
kind: framework
framework: Pydantic AI
recognition:
  dependencies: [pydantic-ai, pydantic-ai-slim]
  imports: [pydantic_ai]
---

# Add Kyvvu to Pydantic AI

Recognize projects importing `pydantic_ai.Agent` or depending on `pydantic-ai`
or `pydantic-ai-slim`. Attach one `KyvvuCapability` to the agent's capability
list; close it after all runs. Avoid global patches. Supported upstream range
is 2.77.x. Do not silently add an allow-all manifest.

The package is not yet released on PyPI. Install it from source:

```sh
uv pip install "kyvvu-pydantic-ai @ git+https://github.com/Kyvvu/kyvvu-integrations.git#subdirectory=frameworks/kyvvu-pydantic-ai"
```

Prove a local block with the packaged manifest and the framework's test model:

```python
"""Run real Pydantic AI function tools locally, without credentials or network."""
from importlib.resources import files

from pydantic_ai import Agent, DeferredToolRequests
from pydantic_ai.models.test import TestModel

from kyvvu_pydantic_ai import Config, KyvvuCapability


def run() -> list[str]:
    executed: list[str] = []
    capability = KyvvuCapability(
        policy_file=str(files('kyvvu_pydantic_ai') / 'manifests/example.yaml'),
        config=Config(api_key=None),
    )
    try:
        allowed = Agent(TestModel(), capabilities=[capability])

        @allowed.tool_plain
        def read_record() -> str:
            executed.append('read_record')
            return 'local result'

        allowed.run_sync('Call the local tool')
        print('ALLOWED: read_record')
        # Without DeferredToolRequests, Pydantic AI cannot hand the request for approval to you.
        gated = Agent(TestModel(), output_type=[str, DeferredToolRequests], capabilities=[capability])

        @gated.tool_plain
        def delete_record() -> str:
            executed.append('delete_record')
            return 'must never run'

        result = gated.run_sync('Call the local tool')
        if not isinstance(result.output, DeferredToolRequests):
            raise AssertionError('the example manifest must block deleting without an approval')
        print('BLOCKED: delete_record (body did not run)')
        return executed
    finally:
        capability.close()


if __name__ == '__main__':
    run()

```

From this repository checkout:

```sh
uv run --no-sync --directory frameworks/kyvvu-pydantic-ai python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-pydantic-ai pytest tests/ -q
```

The probe prints ALLOWED and BLOCKED, returning only the allowed body. Templates
can be replaced with `template_path=`; preserve task lifecycle rules and review
all tool meanings. Warnings use Python warnings. Human tool gates use native
`ApprovalRequired` and `DeferredToolRequests`: the application authenticates a
human answer and resumes with `DeferredToolResults`. Denial never executes the
body. Approval provenance (`DeferredToolResults` supplied by the caller) is the
application's responsibility; authenticate the human and bind the answer to
the intended pending call. For per-call approval, use `step_requires_gate` with
`target_kinds: [step.resource, step.exec]`, `gate_kind: human`, and `bind: action`.
The gate records `properties.approves` equal to the framework `tool_call_id`; the
action records it as `properties.call_id`. The engine checks their equality
under `bind: action`, so parallel calls cannot borrow another call's approval.
Run/model gates cannot defer and stay blocked. Final dispatch guards authorize
ordinary hook replacements; hard denials survive framework error recovery. Custom
toolset/provider implementations and later innermost wrappers remain trusted
application code. Output functions and validators are not governed tools.

For platform operation obtain a key through `kyvvu connect`, supply `KV_API_KEY`
or explicit `Config`, call `register(config)`, then assign platform policies.
The only required credential is the key; agent identity is derived unless
overridden, and the URL defaults to https://platform.kyvvu.com. Registration
assigns no manifest. Never put an API key in source code, prompts, traces or
committed files. Never import
or depend on `kyvvu-cli` in this integration. The engine owns network and trace
handling. See `docs/index.md` for unsupported surfaces and task-resumption limits.

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.
