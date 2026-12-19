"""The decorator offline trial, discovered by the platform CLI."""
from typing import Optional, List
import typer

app = typer.Typer()

@app.callback(invoke_without_command=True)
def try_cmd(
    ctx: typer.Context,
    manifest: Optional[List[str]] = typer.Option(
        None,
        "--manifest",
        "-m",
        help="Manifest YAML to enforce (repeatable). Default: the decorator example manifest.",
    ),
    steps: Optional[str] = typer.Option(
        None, "--steps", help="YAML file describing your own behavior path."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit JSON instead of a report."),
    record_trial: bool = typer.Option(
        False,
        "--record-trial",
        help="Opt in to a local trial marker in ~/.kyvvu. Off by default; sent nowhere.",
    ),
    forget_trial: bool = typer.Option(
        False, "--forget-trial", help="Delete the local trial marker and exit."
    ),
) -> None:
    """Enforce policies offline — no account, no API key, no network."""
    from kyvvu.try_cmd import try_command
    try_command(
        quiet=bool(ctx.meta.get('kyvvu.quiet', False)),
        manifest=manifest,
        steps=steps,
        as_json=json_output,
        record_trial=record_trial,
        forget_trial=forget_trial,
    )



kind = 'framework'
install_hint = 'pip install kyvvu'
