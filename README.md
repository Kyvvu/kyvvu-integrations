<p align="center">
  <img src="docs/assets/kyvvu-logo.png" alt="Kyvvu" width="96">
</p>

# kyvvu-integrations

Framework and harness integrations for the [Kyvvu policy engine](https://docs.kyvvu.com/engine),
plus shared behavior templates and integration development tools. Integrations
capture agent events and enforce the engine's allow, warn, or block decisions.

| Integration | Kind | Package | Guide |
| --- | --- | --- | --- |
| Decorator | Framework | `kyvvu` | [README](frameworks/kyvvu-decorator/README.md) |
| LangChain | Framework | `kyvvu-langchain` | [README](frameworks/kyvvu-langchain/README.md) |
| LangGraph | Framework | `kyvvu-langgraph` | [README](frameworks/kyvvu-langgraph/README.md) |
| CrewAI | Framework | `kyvvu-crewai` | [README](frameworks/kyvvu-crewai/README.md) |
| Pydantic AI | Framework | `kyvvu-pydantic-ai` (not yet released; install from source) | [README](frameworks/kyvvu-pydantic-ai/README.md) |
| Claude Code | Harness | `kyvvu-claude` | [README](harnesses/kyvvu-claude/README.md) |
| Claude app (desktop, web, phone) | Harness | `kyvvu-claude-desktop` (not yet released; install from source; logs and does not block) | [README](harnesses/kyvvu-claude-desktop/README.md) |
| OWASP Agent Control Standard | Harness | `kyvvu-acs` | [README](harnesses/kyvvu-acs/README.md) |
| Hermes Agent | Harness | `kyvvu-hermes` | [README](harnesses/kyvvu-hermes/README.md) |

See [integration status](STATUS.md) for verified behavior and engine versions.

## Install and try

Install the decorator integration and CLI for an offline trial:

```sh
pip install kyvvu-cli kyvvu
kyvvu try
```

The `kyvvu` command comes from `kyvvu-cli`; the `kyvvu` package provides the
decorator integration. The trial needs no account or API key. For another
integration, install its package from the table and follow its README.

Examples are source files and are not included in wheels. To run the decorator's
offline example, which allows one call and blocks another before its body runs:

```sh
git clone https://github.com/Kyvvu/kyvvu-integrations.git
cd kyvvu-integrations
python frameworks/kyvvu-decorator/examples/offline.py
```

## Manifests

A manifest is a file with policies. Every integration ships a few, and uses one of them when you run it
without an API key:

| Integration | Used by default without an API key | Other manifests in the package |
| --- | --- | --- |
| Decorator | [`example.yaml`](frameworks/kyvvu-decorator/kyvvu/manifests/example.yaml) | |
| LangChain | [`example.yaml`](frameworks/kyvvu-langchain/kyvvu_langchain/manifests/example.yaml) | [`sql-agent.yaml`](frameworks/kyvvu-langchain/kyvvu_langchain/manifests/sql-agent.yaml) |
| LangGraph | [`example.yaml`](frameworks/kyvvu-langgraph/kyvvu_langgraph/manifests/example.yaml) | [`node-permissions.yaml`](frameworks/kyvvu-langgraph/kyvvu_langgraph/manifests/node-permissions.yaml) |
| CrewAI | [`example.yaml`](frameworks/kyvvu-crewai/kyvvu_crewai/manifests/example.yaml) | |
| Pydantic AI | [`example.yaml`](frameworks/kyvvu-pydantic-ai/kyvvu_pydantic_ai/manifests/example.yaml) | |
| Claude Code | [`claude-code-safety.yaml`](harnesses/kyvvu-claude/kyvvu_claude/manifests/claude-code-safety.yaml) | [`read-only.yaml`](harnesses/kyvvu-claude/kyvvu_claude/manifests/read-only.yaml), [`no-network.yaml`](harnesses/kyvvu-claude/kyvvu_claude/manifests/no-network.yaml), [`example.yaml`](harnesses/kyvvu-claude/kyvvu_claude/manifests/example.yaml) |
| Claude app | [`claude-desktop.yaml`](harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/manifests/claude-desktop.yaml) | [`example.yaml`](harnesses/kyvvu-claude-desktop/kyvvu_claude_desktop/manifests/example.yaml) |
| Hermes Agent | [`hermes-safety.yaml`](harnesses/kyvvu-hermes/kyvvu_hermes/manifests/hermes-safety.yaml) | [`read-only.yaml`](harnesses/kyvvu-hermes/kyvvu_hermes/manifests/read-only.yaml), [`no-network.yaml`](harnesses/kyvvu-hermes/kyvvu_hermes/manifests/no-network.yaml), [`example.yaml`](harnesses/kyvvu-hermes/kyvvu_hermes/manifests/example.yaml) |
| OWASP Agent Control Standard | [`acs-guardian.yaml`](harnesses/kyvvu-acs/kyvvu_acs/manifests/acs-guardian.yaml) | [`acs-example-guardian.yaml`](harnesses/kyvvu-acs/kyvvu_acs/manifests/acs-example-guardian.yaml), [`example.yaml`](harnesses/kyvvu-acs/kyvvu_acs/manifests/example.yaml) |

`example.yaml` is the same file everywhere. It asks for an approval before a tool deletes something or
runs code, stops sending after a tool read personal data, and warns about loops and about steps that
Kyvvu does not recognise.

To use another manifest, give the path of the file:

| Integration | How |
| --- | --- |
| Decorator, LangChain, LangGraph, CrewAI | `Kyvvu(policy_file="path/to/manifest.yaml")`, or `KV_POLICY_FILE=path/to/manifest.yaml` |
| Pydantic AI | `KyvvuCapability(policy_file="path/to/manifest.yaml")`, or `KV_POLICY_FILE` |
| Claude Code | `kyvvu-claude setup --local --manifest path/to/manifest.yaml` |
| Hermes Agent | `kyvvu-hermes setup --local --manifest path/to/manifest.yaml` |
| OWASP Agent Control Standard | `kyvvu-acs serve --policy-file path/to/manifest.yaml` |

These manifests are examples. They show what Kyvvu can check, and give no guarantee that an agent is
secure. More examples, for regulations and use cases, are in
[Kyvvu/manifests](https://github.com/Kyvvu/manifests).

For agents that people rely on, use the [Kyvvu platform](https://docs.kyvvu.com/getting-started/connect/). It has
maintained manifests, shows what all your agents did, and lets you assign and change manifests without
changing an agent. With an API key, an agent only uses the manifests that you assign there.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks, and the
[integration factory guide](utilities/README.md) to add an integration.
Integrations may depend on the engine and one another; the engine does not
depend on integrations. Run `make check` before requesting review.

[Documentation](https://docs.kyvvu.com/)

Questions and ideas: [Kyvvu Discussions](https://github.com/orgs/Kyvvu/discussions).
