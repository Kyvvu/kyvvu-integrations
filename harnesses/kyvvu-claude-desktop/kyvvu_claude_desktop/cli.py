"""The ``kyvvu-claude-desktop`` command."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Annotated

import typer

from kyvvu_claude_desktop import build, serve_process
from kyvvu_claude_desktop import config as config_mod
from kyvvu_claude_desktop.__version__ import __version__

app = typer.Typer(help="Kyvvu logging for the Claude app.", no_args_is_help=True, pretty_exceptions_enable=False)


def _fail(message: str) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(1)


@app.command()
def plugin(
    wheel: Annotated[list[Path], typer.Option("--wheel", help="Wheel to put in the plugin; repeat for more.", exists=True)],
    output: Annotated[Path, typer.Option("--output", help="Where to write the plugin.")] = Path("kyvvu.zip"),
    local: Annotated[bool, typer.Option("--local", help="Build without a key; the log stays on the machine.")] = False,
    agent_key: Annotated[str, typer.Option("--agent-key", help="Name of the agent on the platform.")] = config_mod.AGENT_KEY,
    api_url: Annotated[str, typer.Option("--api-url", help="Kyvvu platform URL.")] = config_mod.DEFAULT_API_URL,
    environment: Annotated[str, typer.Option("--environment", help="development, staging or production.")] = "production",
    fail_mode: Annotated[str, typer.Option(
        "--fail-mode", help="open or closed: whether a tool call that cannot be checked runs.")] = "open",
) -> None:
    """Build the plugin to upload to Claude. Its API key comes from KV_API_KEY or a prompt."""
    if fail_mode not in {"open", "closed"}:
        raise _fail("--fail-mode must be open or closed")
    value = "" if local else os.environ.get("KV_API_KEY") or typer.prompt("Kyvvu API key", hide_input=True)
    config = config_mod.Config(
        api_key=value.strip(), agent_key=agent_key, api_url=api_url.rstrip("/"), environment=environment,
        fail_mode=fail_mode)
    typer.echo(f"Wrote {build.build_plugin(output, wheel, config)}."
               + ("" if config.local else " It holds your API key: upload it to your own Claude account and do not share it."))


@app.command()
def setup(
    api_key: Annotated[str, typer.Option("--api-key", help="Kyvvu API key; KV_API_KEY is read when omitted.")] = "",
    key_file: Annotated[Path | None, typer.Option("--key-file", help="kyvvu-key.json in the plugin.")] = None,
    local: Annotated[bool, typer.Option("--local", help="Log to a file on this machine, without an account.")] = False,
    template_file: Annotated[str, typer.Option("--template-file", help="Behavior template whose rules are tried first.")] = "",
) -> None:
    """Save the configuration of this machine and register the agent. The plugin runs this command."""
    directory = config_mod.config_dir()
    try:
        config = config_mod.load(directory)
        if key_file:
            for name, value in config_mod.read_object(key_file).items():
                if name in build.KEY_FIELDS and value:
                    setattr(config, name, str(value))
    except config_mod.ConfigLoadError as exc:
        raise _fail(str(exc)) from exc
    config.api_key = "" if local else api_key or (config.api_key if key_file else os.environ.get("KV_API_KEY") or config.api_key)
    if not local and not config.api_key:
        raise _fail("no API key. Create one on the Kyvvu platform and set KV_API_KEY, or use --local.")
    if template_file:
        config.template_file = str(Path(template_file).expanduser().resolve())
    before = (directory / "config.json").read_text(encoding="utf-8") if (directory / "config.json").exists() else ""
    if config.local:
        config.agent_id = None
    else:
        from kyvvu_claude_desktop.agent import RegistrationError, register_agent

        try:
            config.agent_id = register_agent(config)
        except RegistrationError as exc:
            raise _fail(f"registration with {config.api_url} failed: {exc}") from exc
    path = config_mod.save(config, directory)
    if path.read_text(encoding="utf-8") == before:
        typer.echo("Already set up; nothing changed.")
        return
    serve_process.stop(directory)
    typer.echo(f"Local mode, trace in {config.log_location or directory / 'trace.jsonl'}." if config.local
               else f"Agent {config.agent_key} ({config.agent_id}) at {config.api_url}.")


@app.command()
def status() -> None:
    """Show the configuration and the state of the Kyvvu process on this machine."""
    directory = config_mod.config_dir()
    config = config_mod.load(directory)
    if not (directory / "config.json").exists():
        typer.echo("Not set up on this machine.")
        raise typer.Exit(1)
    pid = serve_process.running_pid(directory)
    typer.echo(f"kyvvu-claude-desktop {__version__}")
    typer.echo("Log:      " + (str(config.log_location or directory / "trace.jsonl") if config.local
                               else f"{config.api_url}, agent {config.agent_key} ({config.agent_id})"))
    typer.echo(f"Process:  {f'running, pid {pid}' if pid else 'not running'}")
    typer.echo(f"Lost:     {serve_process.undelivered(directory)} report(s) did not reach the platform")
    typer.echo(f"Messages: {serve_process.log_path(directory)} and {directory / 'hook.log'}")


@app.command()
def serve() -> None:
    """Run the Kyvvu process. The plugin starts it."""
    directory = config_mod.config_dir()
    try:
        serve_process.run(config_mod.load(directory), directory)
    except (config_mod.ConfigLoadError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc


@app.command()
def uninstall() -> None:
    """Stop the Kyvvu process and delete the configuration of this machine. Remove the plugins in Claude."""
    directory = config_mod.config_dir()
    serve_process.stop(directory)
    if directory.exists():
        shutil.rmtree(directory)
        typer.echo(f"Deleted {directory}.")
    typer.echo("Remove the plugin Kyvvu under Customize, Plugins in Claude.")


def main() -> None:
    if sys.platform == "win32":
        raise SystemExit("kyvvu-claude-desktop runs on Linux and macOS, not on Windows")
    app()
