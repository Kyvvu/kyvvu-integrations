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

It prints `ALLOWED: safe` and `BLOCKED: forbidden before execution`. The example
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
