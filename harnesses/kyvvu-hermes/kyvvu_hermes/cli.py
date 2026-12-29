"""The ``kyvvu-hermes`` command: setup, status, uninstall and the process that checks the calls."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from kyvvu_hermes import config as config_mod
from kyvvu_hermes import hermes_version, serve_process
from kyvvu_hermes import install as install_mod
from kyvvu_hermes.__version__ import __version__

app = typer.Typer(
    help="Kyvvu policy enforcement for Hermes Agent.", no_args_is_help=True, pretty_exceptions_enable=False,
)
CONNECT_HINT = (
    "Get an API key with `kyvvu connect` (pip install kyvvu-cli), then run "
    "`kyvvu-hermes setup --api-key \"$KV_API_KEY\"`. To run without an account, use `kyvvu-hermes setup --local`."
)


def _warn_version(version: str) -> None:
    if message := hermes_version.warning(version):
        typer.echo(f"WARNING: {message}", err=True)


def _warn_owner(home: Path) -> None:
    if message := install_mod.owner_warning(home):
        typer.echo(f"WARNING: {message}", err=True)


def _plugin_settings(config: config_mod.Config) -> dict[str, Any]:
    return {
        "serve_command": [sys.executable, "-m", "kyvvu_hermes", "serve"],
        "fail_mode": config.fail_mode,
        "enforce": config.enforce,
        "external_sidecar": config.external_sidecar,
        # Together below Hermes' own limit of 30 seconds for a plugin hook.
        "timeout_seconds": 10,
        "start_timeout_seconds": 15,
        "version": __version__,
    }


def _fail(message: str) -> typer.Exit:
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(1)


@app.command()
def setup(
    api_key: Annotated[str, typer.Option("--api-key", help="Kyvvu API key; KV_API_KEY is read when omitted.")] = "",
    local: Annotated[bool, typer.Option("--local", help="Run without an account, on a local manifest.")] = False,
    manifest: Annotated[str, typer.Option("--manifest", help="Local manifest for --local (default: the packaged Hermes Safety example).")] = "",
    hermes_home: Annotated[str, typer.Option("--hermes-home", help="Hermes home (default: HERMES_HOME or ~/.hermes).")] = "",
    agent_key: Annotated[str, typer.Option("--agent-key", help="Name of this agent on the platform.")] = "",
    api_url: Annotated[str, typer.Option("--api-url", help="Kyvvu platform URL.")] = "",
    fail_mode: Annotated[str, typer.Option("--fail-mode", help="open or closed: what happens to tool calls when the Kyvvu process does not answer.")] = "",
    external_sidecar: Annotated[bool | None, typer.Option("--external-sidecar/--managed-sidecar", help="Whether something else runs `kyvvu-hermes serve --foreground` (default: the plugin starts it).", show_default=False)] = None,
    monitor: Annotated[bool, typer.Option("--monitor", help="Record violations without blocking.")] = False,
    enforce: Annotated[bool, typer.Option("--enforce", help="Block violations (the default).")] = False,
) -> None:
    """Install the Kyvvu plugin into Hermes and save the configuration."""
    if sys.platform == "win32":  # the plugin would not load, and Hermes would run without Kyvvu
        raise _fail("kyvvu-hermes runs on macOS and Linux, not on Windows")
    directory = config_mod.config_dir()
    try:
        config = config_mod.load(directory)
    except config_mod.ConfigLoadError as exc:
        raise _fail(str(exc)) from exc
    before = json.dumps(config.__dict__, sort_keys=True)
    key = api_key or os.environ.get("KV_API_KEY", "")
    if local:
        key = ""
    elif not key and not config.api_key and not (directory / "config.json").exists():
        if sys.stdin.isatty():
            typer.echo("No API key given. " + CONNECT_HINT)
            key = typer.prompt("Kyvvu API key (leave empty for local mode)", default="", show_default=False, hide_input=True)
        else:
            raise _fail("no API key. " + CONNECT_HINT)
    if local or key:
        config.api_key = key
    if api_url:
        config.api_url = api_url.rstrip("/")
    if agent_key:
        config.agent_key = agent_key
    if manifest:
        if not Path(manifest).expanduser().is_file():
            raise _fail(f"manifest {manifest} does not exist")
        config.policy_file = str(Path(manifest).expanduser().resolve())
    if fail_mode:
        if fail_mode not in {"open", "closed"}:
            raise _fail("--fail-mode takes open or closed")
        config.fail_mode = fail_mode
    if external_sidecar is not None:
        config.external_sidecar = external_sidecar
    if monitor and enforce:
        raise _fail("choose one of --monitor and --enforce")
    if monitor or enforce:
        config.enforce = enforce
    home = install_mod.hermes_home(hermes_home or config.hermes_home)
    config.hermes_home = str(home)
    if config.local:
        config.agent_id = None
    else:
        from kyvvu_hermes.agent import RegistrationError, register_agent

        try:
            config.agent_id = register_agent(config)
        except RegistrationError as exc:
            raise _fail(f"registration with {config.api_url} failed: {exc}") from exc
    try:
        changes = install_mod.install(home, directory / "install.json")
    except install_mod.InstallError as exc:
        raise _fail(str(exc)) from exc
    serve_process.ensure_token(directory)
    config_mod.secure_dir(serve_process.run_dir(directory))
    settings = json.dumps(_plugin_settings(config), indent=2, sort_keys=True) + "\n"
    settings_path = serve_process.plugin_dir(directory) / "plugin.json"
    if not settings_path.exists() or settings_path.read_text(encoding="utf-8") != settings:
        config_mod.secure_write(settings_path, settings)
        changes.append(f"wrote {settings_path}")
    if json.dumps(config.__dict__, sort_keys=True) != before or not (directory / "config.json").exists():
        config_mod.save(config, directory)
        changes.append(f"saved {directory / 'config.json'}")
    if (changes or serve_process.outdated(directory)) and serve_process.stop(directory):
        changes.append("stopped the running Kyvvu process; the next Hermes event starts it with the new configuration")
    for change in changes:
        typer.echo(f"  {change}")
    if not changes:
        typer.echo("Already set up; nothing changed.")
    if config.local:
        typer.echo(f"Local mode: enforcing {serve_process.policy_file(config)}")
    else:
        typer.echo(f"Platform mode: agent {config.agent_key} ({config.agent_id}) at {config.api_url}.")
        typer.echo("Assign manifests to this agent on the platform; until then its steps are recorded and nothing is blocked.")
    _warn_version(hermes_version.installed(home))
    _warn_owner(home)
    typer.echo("Start a new Hermes session to load the plugin. Check with `kyvvu-hermes status`.")


@app.command()
def uninstall(
    purge: Annotated[bool, typer.Option("--purge", help="Also delete the saved configuration and logs.")] = False,
) -> None:
    """Remove the plugin from Hermes and restore its previous configuration."""
    directory = config_mod.config_dir()
    changes = []
    if serve_process.stop(directory):
        changes.append("stopped the Kyvvu process")
    try:
        changes += install_mod.uninstall(directory / "install.json")
    except install_mod.InstallError as exc:
        raise _fail(str(exc)) from exc
    shutil.rmtree(serve_process.plugin_dir(directory), ignore_errors=True)
    run_dir = serve_process.run_dir(directory)
    for name in ("serve.sock", "serve.lock", "serve.pid"):
        (run_dir / name).unlink(missing_ok=True)
    if purge:
        serve_process.log_path(directory).unlink(missing_ok=True)
        (directory / "config.json").unlink(missing_ok=True)
    if run_dir.is_dir() and not any(run_dir.iterdir()):
        run_dir.rmdir()
    if purge:
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
        changes.append(f"deleted the configuration in {directory}")
    for change in changes:
        typer.echo(f"  {change}")
    typer.echo("Kyvvu is removed from Hermes." if changes else "Nothing to remove.")


@app.command()
def status() -> None:
    """Show whether the plugin is installed and which policies are in effect."""
    directory = config_mod.config_dir()
    try:
        config = config_mod.load(directory)
    except config_mod.ConfigLoadError as exc:
        raise _fail(str(exc)) from exc
    if not (serve_process.plugin_dir(directory) / "plugin.json").exists():
        typer.echo("Not set up. Run `kyvvu-hermes setup`.")
        raise typer.Exit(1)
    home = Path(config.hermes_home)
    installed = install_mod.plugin_installed(home)
    enabled = install_mod.plugin_enabled(home)
    typer.echo(f"kyvvu-hermes {__version__}")
    version = hermes_version.installed(home)
    typer.echo(f"Hermes:       {version or 'unknown version'}, home {home}")
    typer.echo(f"Plugin:       {'installed' if installed else 'missing or from another version (run setup)'}"
               f", {'enabled' if enabled else 'not enabled (run setup)'}")
    typer.echo(f"Mode:         {'enforce' if config.enforce else 'monitor'}, fail_mode={config.fail_mode}")
    if config.local:
        typer.echo(f"Policies:     local manifest {serve_process.policy_file(config)}")
    else:
        typer.echo(f"Policies:     platform {config.api_url}, agent {config.agent_key} ({config.agent_id})")
    pid = serve_process.running_pid(directory)
    if config.external_sidecar:
        socket = serve_process.socket_path(directory)
        typer.echo(f"Process:      started separately, socket {socket} {'present' if socket.exists() else 'missing'}")
    else:
        typer.echo(f"Process:      {'running, pid ' + str(pid) if pid else 'not running (starts on the next Hermes event)'}")
    typer.echo(f"Log:          {serve_process.log_path(directory)}")
    _warn_version(version)
    _warn_owner(home)
    if not (installed and enabled):
        raise typer.Exit(1)


@app.command()
def serve(
    foreground: Annotated[bool, typer.Option("--foreground", help="Stay attached and never stop when idle, for a supervisor or container.")] = False,
) -> None:
    """Run the process that checks the calls. The Hermes plugin starts it when needed."""
    directory = config_mod.config_dir()
    try:
        serve_process.run(config_mod.load(directory), directory, foreground=foreground)
    except (config_mod.ConfigLoadError, FileNotFoundError) as exc:
        raise _fail(str(exc)) from exc


@app.command()
def stop() -> None:
    """Stop the Kyvvu process. The next Hermes event starts it again."""
    typer.echo("Stopped the Kyvvu process." if serve_process.stop(config_mod.config_dir()) else "No Kyvvu process is running.")


def main() -> None:
    app()
