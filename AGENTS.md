# Integration development

Follow the [factory guide](utilities/README.md).
The engine depends on no integration; the CLI and platform depend only on the
engine. Integrations may depend on the engine and other integrations, including
kyvvu-templates. Never depend on or import kyvvu-cli, including in tests.
CLI plugins expose a Typer app and plain diagnostic data without importing it.
Keep sibling requirements within their declared major compatibility range.
Run uv sync --all-packages --all-extras, ruff, mypy --strict and pytest per package.
