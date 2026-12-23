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
| OWASP Agent Control Standard | Harness | `kyvvu-acs` | [README](harnesses/kyvvu-acs/README.md) |
| Hermes Agent | Harness | `kyvvu-hermes` (not yet released; install from source) | [README](harnesses/kyvvu-hermes/README.md) |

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

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) for setup and checks, and the
[integration factory guide](utilities/README.md) to add an integration.
Integrations may depend on the engine and one another; the engine does not
depend on integrations. Run `make check` before requesting review.

[Documentation](https://docs.kyvvu.com/)
