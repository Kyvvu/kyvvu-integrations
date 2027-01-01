"""Claude Code commands for the ``kyvvu`` CLI.

Commands:
    setup           — Interactive setup and agent registration
    hooks install   — Install Claude Code hook configuration
    uninstall       — Remove Kyvvu hooks from Claude Code (also hooks remove)
    hook            — Hook entry point (called by Claude Code, not user-facing)
    status          — Show current configuration and status
    policies        — Display cached policies as a table
    refresh         — Force policy refresh from API
"""

from __future__ import annotations

import contextlib
import importlib.metadata
import io
import json
import logging
import os
import shlex
import shutil
import sys
import sysconfig
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from kyvvu_claude import exit_codes
from kyvvu_claude import config as config_mod
from kyvvu_claude import report as report_mod
from kyvvu_claude.agent import (
    declared_tools,
    RegistrationError,
    register_agent,
    registered_owner_id,
)
from kyvvu_claude.session_handlers import (
    RefreshResult,
    _load_policy_cache,
    _refresh_policies,
)
from kyvvu_claude.hook_entry import main as run_hook
from kyvvu_claude.hook_protocol import HOOK_TIMEOUTS as _HOOK_TIMEOUTS
from kyvvu_claude.migration import migrate_legacy_state
from kyvvu_claude.secure_storage import permission_problems, secure_dir, secure_write


def _read_cache_or_report() -> list[dict[str, Any]] | None:
    """Read the policy cache, reporting corruption instead of raising.

    ``_load_policy_cache`` raises on a malformed cache so the enforcement path
    cannot mistake "unreadable" for "no policies". The CLI is the diagnostic
    surface for exactly that failure, so here the error must be printed, not
    propagated as a traceback.

    Returns:
        The cached policy list, or ``None`` when the cache is unreadable.
    """
    try:
        return _load_policy_cache()
    except ValueError as exc:
        console.print(f"[red]Policy cache is unreadable:[/red] {exc}")
        console.print(
            "[yellow]Nothing is being enforced from this cache. "
            "Run 'kyvvu-claude refresh' to rebuild it.[/yellow]"
        )
        return None


app = typer.Typer(
    name="claude",
    help="Kyvvu compliance integration for Claude Code.",
    no_args_is_help=True,
)
console = Console()


# ---------------------------------------------------------------------------
# setup
# ---------------------------------------------------------------------------


def _evaluate_registration_policies(cfg: config_mod.Config) -> None:
    """Evaluate agent_registration policies after successful registration.

    Runs locally via the PolicyEngine — no extra API call needed.
    In enforce mode, blocks on violations. In monitor mode, warns only.

    Args:
        cfg: Current (initialized) configuration.
    """
    cached = _read_cache_or_report()
    if not cached:
        return

    import platform as platform_mod

    from kyvvu_engine import PolicyEngine
    from kyvvu_engine import PolicyLoadError
    from kyvvu_engine import Action, EvalContext

    engine = PolicyEngine()
    try:
        engine.load_policies(cached)
    except PolicyLoadError as exc:
        console.print(f"[red]The cached policy set cannot be loaded:[/red] {exc}")
        raise typer.Exit(exit_codes.ERROR)

    agent_data = {
        "agent_key": cfg.agent_key,
        "name": f"Claude Code ({platform_mod.node().split('.')[0]})",
        "purpose": "AI-assisted software development via Claude Code",
        "environment": cfg.environment,
        "risk_classification": cfg.risk_classification,
        "declared_tools": declared_tools(cfg),
        "owner_id": registered_owner_id(cfg, config_mod.CONFIG_DIR),
    }

    eval_ctx = EvalContext(
        agent_id=cfg.agent_id or "",
        environment=cfg.environment,
        risk_classification=cfg.risk_classification,
    )

    result = engine.evaluate_registration(agent_data, eval_ctx)

    if result.action == Action.block:
        violated = [p for p in result.policies if p.violated]
        for v in violated:
            console.print(f"  [red]VIOLATION[/red]: {v.name} ({v.severity})")
        if cfg.enforce:
            console.print("\n[red]Registration blocked by policy. Fix violations and retry.[/red]")
            raise typer.Exit(exit_codes.ERROR)
        else:
            console.print("\n[yellow]Registration policy violations (monitor mode — continuing).[/yellow]")
    elif result.action == Action.warn:
        violated = [p for p in result.policies if p.violated]
        for v in violated:
            console.print(f"  [yellow]WARNING[/yellow]: {v.name} ({v.severity})")


_ENVIRONMENTS = ("development", "qa", "staging", "production")


def _read_api_key(api_key: str | None) -> str:
    """Return the API key without ever echoing it.

    A key given as ``--api-key`` or ``KV_API_KEY`` is used as is. Otherwise it
    is read from the terminal with echo off, or -- when stdin is a pipe --
    as one line straight from stdin. ``getpass`` on a pipe cannot turn echo
    off, says so with a ``GetPassWarning``, and falls back to reading the line
    anyway; reading it here does the same without the warning, and nothing
    is written back to the terminal either way.

    Args:
        api_key: The key from ``--api-key`` or ``KV_API_KEY``, if any.

    Returns:
        The key, stripped.

    Raises:
        typer.Exit: When no key is given.
    """
    if api_key:
        key = api_key.strip()
        console.print(
            f"API key: {config_mod.Config(api_key=key).masked_api_key()} "
            "(from --api-key / KV_API_KEY)"
        )
    elif sys.stdin.isatty():
        key = str(typer.prompt("API key", hide_input=True)).strip()
    else:
        console.print("API key: ", end="")
        key = sys.stdin.readline().strip()
        console.print()
    if not key:
        console.print("[red]An API key is required. Run kyvvu connect to get one.[/red]")
        raise typer.Exit(exit_codes.AUTH_REQUIRED)
    return key


#: Where ``--local`` setup writes the trace, per the issue's defaults table.
LOCAL_TRACE_FILE = "trace.jsonl"


def _run_history_report() -> None:
    """Run ``kyvvu-claude report --since 30d`` as the last setup step.

    Any failure replaying the developer's own transcripts must not fail setup,
    which has already registered the agent and installed the hooks, so the
    report's problems are printed and swallowed here.
    """
    try:
        report(since="30d", project=None, manifest=None, json_output=False)
    except typer.Exit as exc:
        # The report exits non-zero when it can resolve no policy set to replay
        # against. Setup has already registered the agent and installed the
        # hooks, so that is a skipped report, not a failed setup.
        if exc.exit_code:
            console.print(
                "[yellow]Skipped the history report: no policy set to replay "
                "against yet.[/yellow]"
            )
    except Exception as exc:  # noqa: BLE001 — a report failure must not fail setup
        console.print(f"[yellow]Could not replay recent sessions: {exc}[/yellow]")


def _ensure_sidecar_running() -> None:
    """Remove the retired per-user resident service, when one is installed.

    The per-session design uses one ``kyvvu-serve`` per Claude session -- started
    at SessionStart, stopped at SessionEnd -- the owner of the engine runner,
    so this package installs no service of its own. What setup does for the
    sidecar's former self is the upgrade path: on a machine whose
    ``com.kyvvu.claude.sidecar`` launchd plist or
    ``kyvvu-claude-sidecar.service`` systemd unit an earlier release left
    behind, unload and delete it, best effort, so it cannot keep the retired
    resident application running (or crash-looping on a removed entry point).
    A machine that never had the service sees no service-manager call at all.
    """
    from kyvvu_claude import service

    try:
        service.stop_and_uninstall()
    except service.ServiceError as exc:
        console.print(
            f"[yellow]Could not fully remove the retired sidecar service: {exc}[/yellow]"
        )


# ---------------------------------------------------------------------------
# report (history replay)
# ---------------------------------------------------------------------------


@app.command()
def report(
    since: str = typer.Option(
        "30d", "--since", help="Replay sessions modified within this window (e.g. 30d, 7d, 12h)."
    ),
    project: Optional[Path] = typer.Option(
        None, "--project", help="Limit to one project directory (default: all)."
    ),
    manifest: Optional[Path] = typer.Option(
        None, "--manifest", help="Replay against this manifest file instead of the configured source."
    ),
    json_output: bool = typer.Option(
        False, "--json", help="Emit the report as JSON."
    ),
) -> None:
    """Replay past Claude Code sessions and show what the manifest would flag.

    Reads the transcripts Claude Code keeps under ``~/.claude/projects`` and,
    for each, replays every tool call through the same mapper and engine the
    hooks use. It fetches nothing, uploads nothing and changes nothing: the
    replayed sessions never leave the machine.
    """
    cfg = config_mod.load()
    result = report_mod.run(cfg, since=since, project=project, manifest=manifest)
    sessions = result["sessions"]
    totals = result["totals"]

    if json_output:
        console.print_json(data=result)
        return

    console.print(
        f"[bold]History report[/bold] — {totals['sessions']} session(s) in the "
        f"last {since}, replayed against {result['policy_source']}.\n"
    )
    if not sessions:
        console.print("[yellow]No sessions found in that window.[/yellow]")
        return

    for session in sessions:
        console.print(
            f"[bold]{session['project']}[/bold]  {session['date']}  "
            f"session {session['session']}  ({session['tool_calls']} tool call(s))"
        )
        if not session["flagged"]:
            console.print("  [green]nothing flagged[/green]")
        for flag in session["flagged"]:
            colour = "red" if flag["decision"] == "deny" else "yellow"
            verb = "DENY" if flag["decision"] == "deny" else "ASK "
            console.print(
                f"  [{colour}]{verb}[/{colour}] {flag['policy']} ({flag['severity']}) "
                f"— {flag['tool']}: {flag['detail']}"
            )
        console.print()

    console.print(
        f"[bold]Totals:[/bold] {totals['tool_calls']} tool call(s) across "
        f"{totals['sessions']} session(s) — "
        f"[red]{totals['denied']} would be denied[/red], "
        f"[yellow]{totals['asked']} would ask[/yellow]."
    )


@app.command("setup")
def setup(
    ctx: typer.Context,
    repair: bool = typer.Option(
        False, "--repair", help="Repoint existing hooks, preserving registration and configuration."
    ),
    local: bool = typer.Option(
        False,
        "--local",
        help="Configure without an account, enforcing the bundled Claude Code "
             "Safety manifest offline. No registration, fetch or upload.",
    ),
    monitor: bool = typer.Option(
        False,
        "--monitor",
        help="Monitor only: evaluate and log violations without blocking "
             "(sets enforce=false).",
    ),
    manifest: Optional[Path] = typer.Option(
        None,
        "--manifest",
        help="With --local, enforce this manifest file instead of the bundled "
             "Claude Code Safety manifest.",
    ),
    fail_mode: str | None = typer.Option(
        None, "--fail-mode", help="Allow failures (open) or deny PreToolUse on failure (closed)."
    ),
    api_url: str | None = typer.Option(
        None,
        "--api-url",
        envvar="KV_API_URL",
        show_default=False,
        help="Kyvvu API URL. Default: saved kyvvu login session, else https://platform.kyvvu.com.",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        envvar="KV_API_KEY",
        show_default=False,
        help=(
            "Kyvvu agent API key (get one with kyvvu connect). Default: a single hidden "
            "paste prompt. Prefer the KV_API_KEY variable: an option is visible in "
            "the process list and shell history."
        ),
    ),
    owner: str | None = typer.Option(
        None,
        "--owner",
        help=(
            "Email of the workspace member accountable for this agent (EU AI Act "
            "owner). Default: the API key owner's email, filled in by the platform."
        ),
    ),
    agent_key: str | None = typer.Option(
        None,
        "--agent-key",
        envvar="KV_AGENT_KEY",
        help="Agent key to register under. Default: KV_AGENT_KEY, else claude-code-<hostname>-<user>.",
    ),
    environment: str | None = typer.Option(
        None,
        "--environment",
        help="development, qa, staging or production. Default: KV_ENVIRONMENT, else development with --local, "
             "production otherwise.",
    ),
) -> None:
    """One-step setup: paste one API key, or ``--local`` for no account.

    With no flags and no ``KV_API_KEY``, the only prompt is a hidden API-key
    paste; every other value comes from its flag, an environment variable or
    the default. ``--monitor`` turns enforcement into logging;
    ``--local`` configures the integration with no account at all.
    """
    if repair is True:
        console.print("Existing hooks repaired; registration and configuration preserved.")
        return
    console.print("[bold]Kyvvu Claude Code Integration Setup[/bold]\n")

    defaults = config_mod.Config()

    # A custom template set with ``set template-file`` survives a re-run of
    # setup; validate it here so a bad file fails setup with the load error
    # rather than on the first governed tool call.
    existing_template_file = ""
    try:
        saved = config_mod.load()
        existing_template_file = saved.template_file
    except config_mod.ConfigLoadError:
        saved = defaults
        existing_template_file = ""
    _validate_template_file(existing_template_file)

    # Each value comes from its flag, an environment variable, or the default —
    # no prompts. ``--monitor`` forces monitor mode; otherwise enforce is on by
    # default, since ``config.Config.enforce`` defaults to True.
    environment = (environment or os.getenv("KV_ENVIRONMENT") or ("development" if local else "production"))
    environment = environment.strip().lower()
    if environment not in _ENVIRONMENTS:
        raise typer.BadParameter(f"environment must be one of {', '.join(_ENVIRONMENTS)}")
    resolved_agent_key = (agent_key or defaults.agent_key).strip()
    if not resolved_agent_key:
        raise typer.BadParameter("agent key must not be empty")
    resolved_fail_mode = fail_mode or "open"
    if resolved_fail_mode not in ("open", "closed"):
        raise typer.BadParameter("fail mode must be 'open' or 'closed'")
    enforce = not monitor

    if local:
        _setup_local(
            agent_key=resolved_agent_key,
            environment=environment,
            fail_mode=resolved_fail_mode,
            enforce=enforce,
            manifest=manifest,
            template_file=existing_template_file,
        )
        return
    if manifest is not None:
        raise typer.BadParameter("--manifest applies only to --local setup")

    if api_url:
        console.print(f"Kyvvu API URL: {api_url} (from --api-url / KV_API_URL)")
    api_key = api_key or saved.api_key
    host_url = ctx.meta.get("kyvvu.api_url")
    default_url = host_url() if not api_key and callable(host_url) else saved.api_url
    api_url = (api_url or default_url).strip()

    if not api_key:
        provider = ctx.meta.get("kyvvu.connect")
        if callable(provider):
            api_key = provider(api_url=api_url, agent_key=resolved_agent_key)
        else:
            console.print("Run kyvvu connect, then set KV_API_KEY and KV_AGENT_KEY from its .env, or paste a key here.")
    api_key = _read_api_key(api_key)

    cfg = config_mod.Config(
        api_url=api_url.rstrip("/"),
        api_key=api_key,
        agent_key=resolved_agent_key,
        owner_id=(owner or "").strip(),
        environment=environment,
        enforce=enforce,
        fail_mode=resolved_fail_mode,
        template_file=existing_template_file,
    )

    # Register agent
    try:
        agent_id = register_agent(cfg)
    except RegistrationError as exc:
        console.print(f"[red]Registration failed: {exc}[/red]")
        code = exit_codes.AUTH_REQUIRED if exc.status_code in {401, 403} else exit_codes.ERROR
        raise typer.Exit(code)

    cfg.agent_id = agent_id
    # A plain (non-local) setup is the platform source: clear any local manifest
    # a prior ``--local`` run left, so the engine's precedence does not keep it.
    cfg.policy_file = ""
    result = _refresh_policies(cfg)
    _evaluate_registration_policies(cfg)
    config_mod.save(cfg)

    console.print(f"\n[green]Success![/green] Agent registered: {agent_id} (agent key {cfg.agent_key})")
    _print_refresh_result(result)

    path = _do_install_hooks(project=False)
    console.print(f"[green]Hooks installed[/green] at {path}")
    _ensure_sidecar_running()

    console.print("\n[bold]What recent sessions would have flagged:[/bold]")
    _run_history_report()


def _setup_local(
    *,
    agent_key: str,
    environment: str,
    fail_mode: str,
    enforce: bool,
    manifest: Path | None,
    template_file: str = "",
) -> None:
    """Configure ``--local`` mode: one manifest on disk, no account, offline.

    Points the engine at a manifest as its ``policy_file`` — the bundled Claude
    Code Safety manifest by default, or the file *manifest* names — seeds the
    policy cache the hot path reads from that same load, and traces to
    ``trace.jsonl`` as JSON. The manifest is not copied: ``policy_file`` names
    the real file, so there is no second on-disk copy to go stale. No
    registration, no fetch, no upload.
    """
    from kyvvu_engine.manifests import load_manifest

    from kyvvu_claude import bundled_manifest_path, evaluation, policy_cache

    config_dir = config_mod.CONFIG_DIR
    secure_dir(config_dir)
    manifest_path = (manifest or bundled_manifest_path()).resolve()
    policies = evaluation.local_policies(manifest_path)
    trace_path = config_dir / LOCAL_TRACE_FILE

    cfg = config_mod.Config(
        api_url="",
        api_key="",
        agent_key=agent_key,
        # Local mode never registers, so there is no platform-assigned agent_id.
        # The engine still refuses to evaluate under an empty agent and the
        # hooks treat a missing agent_id as "not set up", so a local run is
        # governed by its own stable agent_key as the agent_id — no network, but
        # a real identity to bind the task and policies to.
        agent_id=agent_key,
        environment=environment,
        enforce=enforce,
        fail_mode=fail_mode,
        log_location=str(trace_path),
        log_format="json",
        policy_file=str(manifest_path),
        template_file=template_file,
    )
    # Seed the on-disk cache the cache-only PreToolUse path reads. The hot path
    # parses no manifest by design, so without this a local session would be
    # ungoverned until SessionStart; writing it now makes enforcement work from
    # the first tool call, with no network. The cache is derived from the same
    # manifest ``policy_file`` points at, so there is one source of truth.
    policy_cache.write(policies, config_dir)
    config_mod.save(cfg)

    console.print(
        f"\n[green]Local mode configured.[/green] Enforcing the "
        f"{escape(load_manifest(manifest_path).name or 'local')} manifest "
        f"({len(policies)} policies) from {escape(str(manifest_path))}, "
        f"no account."
    )
    console.print(f"  Trace: {trace_path}")
    path = _do_install_hooks(project=False)
    console.print(f"[green]Hooks installed[/green] at {path}")
    _ensure_sidecar_running()


# ---------------------------------------------------------------------------
# hooks install / hooks remove
# ---------------------------------------------------------------------------

_HOOK_SCRIPT_NAME = "kyvvu-claude-hook"


def _installed_hook_script() -> str:
    """Return the absolute path of the ``kyvvu-claude-hook`` script that was installed.

    Read from the installed distribution's own record of its files, so the
    path follows whichever scheme the installer used. The interpreter's default
    scheme is not that: a ``pip install`` without root falls back to the user
    scheme and puts the script in ``~/.local/bin`` while the default scheme
    still says ``/usr/local/bin``. ``PATH`` and then the default
    scheme are the fallbacks for an install that recorded no file list.
    """
    names = {_HOOK_SCRIPT_NAME, f"{_HOOK_SCRIPT_NAME}.exe"}
    try:
        dist = importlib.metadata.distribution("kyvvu-claude")
    except importlib.metadata.PackageNotFoundError:
        recorded_files: list[importlib.metadata.PackagePath] = []
    else:
        recorded_files = list(dist.files or [])
    for recorded in recorded_files:
        if recorded.name in names:
            script = Path(os.path.normpath(os.path.abspath(str(recorded.locate()))))
            if script.is_file():
                return str(script)
    found = shutil.which(_HOOK_SCRIPT_NAME)
    if found:
        return os.path.abspath(found)
    return str(Path(sysconfig.get_path("scripts")) / _HOOK_SCRIPT_NAME)


#: The hook command installed into Claude Code settings: the ``kyvvu-claude-hook``
#: console script, by absolute path rather than through ``PATH`` (Claude Code
#: runs hooks without the user's shell profile). The installed command appends
#: the event name as an argument (see :func:`_event_hook_command`); this is the
#: bare script path it starts from.
_HOOK_COMMAND = _installed_hook_script()
#: The files a hook command this integration installed runs, in any release and
#: from any location: the console script (current) and the retired thin shell
#: client. Recognised by name, not by full path, because the path moves
#: whenever the virtualenv or interpreter does.
_MANAGED_HOOK_FILES = frozenset({"sidecar_client.sh", "kyvvu-claude-hook"})
#: The two retired ``kyvvu-claude hook`` spellings, as argument vectors.
_RETIRED_HOOK_ARGVS = (("kyvvu", "claude", "hook"), ("kyvvu-claude", "hook"))



def _event_hook_command(event_name: str) -> str:
    """Return the command Claude Code runs for *event_name*.

    The hook entry point reads the event on stdin, so the event name goes to
    the console script as its first argument; the script ignores a trailing
    argument. Claude Code runs the command through a shell, so the script
    path is quoted: an install under a directory whose name has a space still
    names one file.

    Args:
        event_name: The Claude Code hook event name.

    Returns:
        ``<script> <event_name>``, shell-quoted.
    """
    return shlex.join([_HOOK_COMMAND, event_name])


def _is_managed_command(command: object) -> bool:
    """Whether *command* is one this integration installed, now or in the past.

    Matches a current or retired command with or without a trailing event-name
    argument, so a hook installed before the argument was added is still
    recognised and cleaned up. A script is recognised by its file name wherever
    it lives, so a hook an earlier virtualenv or interpreter wrote is ours too.

    Args:
        command: The ``command`` string from a Claude Code hook entry.

    Returns:
        ``True`` when the command (minus any argument) is one of ours.
    """
    if not isinstance(command, str):
        return False
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    for program in [argv, argv[:-1]]:
        if len(program) == 1 and Path(program[0]).name in _MANAGED_HOOK_FILES:
            return True
        if tuple(program) in _RETIRED_HOOK_ARGVS:
            return True
    return False


def _hook_entry(event_name: str, timeout: int = 10) -> dict[str, Any]:
    """Build a single hook entry dict for *event_name*."""
    return {"type": "command", "command": _event_hook_command(event_name), "timeout": timeout}


def _hook_matcher(event_name: str, timeout: int = 10) -> dict[str, Any]:
    """Build a hook matcher dict with an empty matcher (matches all tools)."""
    return {"matcher": "", "hooks": [_hook_entry(event_name, timeout)]}


def _without_managed_hooks(matchers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove our commands, preserving unrelated commands in shared matchers."""
    result = []
    for matcher in matchers:
        hooks = matcher.get("hooks", [])
        cleaned = [hook for hook in hooks if not _is_managed_command(hook.get("command"))]
        if cleaned == hooks:
            result.append(matcher)
        elif cleaned:
            result.append({**matcher, "hooks": cleaned})
    return result


def _repoint_retired_hooks(settings_path: Path) -> None:
    """Point hooks that still call a retired command at the installed hook script.

    The event name the hook is wired to supplies the argument for the new
    command, so a repointed hook carries the same per-event form a fresh install
    writes. Leaves the file untouched when nothing needs changing, so a rerun
    writes nothing.
    """
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    if not isinstance(hooks, dict):
        return
    changed = False
    for event_name, matchers in hooks.items():
        desired = _event_hook_command(event_name)
        for matcher in matchers if isinstance(matchers, list) else []:
            entries = matcher.get("hooks") if isinstance(matcher, dict) else None
            for hook in entries if isinstance(entries, list) else []:
                if not isinstance(hook, dict):
                    continue
                command = hook.get("command")
                if _is_managed_command(command) and command != desired:
                    hook["command"] = desired
                    changed = True
    if changed:
        settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")


@app.callback()
def _migrate_legacy_installation() -> None:
    """Bring state and hooks left by an earlier release up to date, before any command."""
    migrate_legacy_state(config_mod.LEGACY_CONFIG_DIR, config_mod.CONFIG_DIR)
    _repoint_retired_hooks(Path.home() / ".claude" / "settings.json")
    _repoint_retired_hooks(Path.cwd() / ".claude" / "settings.json")


#: Filenames, under the Claude-Code config dir, that carried the configured
#: ``fail_mode`` and ``enforce`` to the retired thin shell client. The client
#: is gone, and the console-script hook reads the configuration itself, so
#: these are written only for a hook an earlier release installed that still
#: runs it.
_FAIL_MODE_NAME = "fail_mode"
_ENFORCE_NAME = "enforce"


def _write_client_settings(cfg: config_mod.Config, config_dir: Path | None = None) -> None:
    """Persist the configured ``fail_mode`` and ``enforce`` for the thin hook client.

    Written ``0o600`` beside the config. The retired client preferred
    ``$KYVVU_FAIL_MODE`` and ``$KYVVU_ENFORCE`` and fell back to these files,
    because the installed hook command carried no environment.

    Args:
        cfg: The configuration whose ``fail_mode`` and ``enforce`` to persist.
        config_dir: Override for the config directory (used in tests).
    """
    target_dir = config_dir or config_mod.CONFIG_DIR
    secure_write(target_dir / _FAIL_MODE_NAME, cfg.fail_mode)
    secure_write(target_dir / _ENFORCE_NAME, "true" if cfg.enforce else "false")


def _do_install_hooks(project: bool = False) -> Path:
    """Install kyvvu-claude hooks into Claude Code settings.

    Merges hook entries with existing settings, replacing any prior
    kyvvu-claude hooks while preserving other hooks. Also refreshes the
    ``fail_mode`` and ``enforce`` files the thin hook client reads, so the
    installed command honours the configured modes.

    Args:
        project: Write to ``.claude/settings.json`` in cwd instead of user-level.

    Returns:
        Path to the settings file written.
    """
    _write_client_settings(config_mod.load())

    if project:
        settings_path = Path.cwd() / ".claude" / "settings.json"
    else:
        settings_path = Path.home() / ".claude" / "settings.json"

    # Load existing settings
    if settings_path.exists():
        try:
            settings: dict[str, Any] = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            settings = {}
    else:
        settings = {}

    hooks = settings.setdefault("hooks", {})

    # Define our hook config per event. SubagentStart/SubagentStop wire the
    # parent->child back-reference and sub-agent boundaries into the flat trail
    hook_config = {
        event_name: _hook_matcher(event_name, timeout)
        for event_name, timeout in _HOOK_TIMEOUTS.items()
    }

    for event_name, our_matcher in hook_config.items():
        existing: list[dict[str, Any]] = hooks.get(event_name, [])

        # Remove any existing kyvvu-claude hooks
        cleaned = _without_managed_hooks(existing)

        # Add ours
        cleaned.append(our_matcher)
        hooks[event_name] = cleaned

    settings["hooks"] = hooks
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    return settings_path


hooks_app = typer.Typer(help="Manage Claude Code hooks", no_args_is_help=True)
app.add_typer(hooks_app, name="hooks")


@hooks_app.command(name="install")
def install_hooks(
    project: bool = typer.Option(False, "--project", help="Write to .claude/settings.json in cwd"),
) -> None:
    """Install Claude Code hooks for compliance monitoring."""
    cfg = config_mod.load()
    if not cfg.is_initialized:
        console.print("[red]Not initialized. Run 'kyvvu-claude setup' first.[/red]")
        raise typer.Exit(exit_codes.ERROR)

    path = _do_install_hooks(project=project)
    console.print(f"[green]Hooks installed[/green] at {path}")


@app.command("uninstall")
@hooks_app.command(name="remove")
def uninstall_hooks(
    ctx: typer.Context,
    project: bool = typer.Option(False, "--project", help="Remove from .claude/settings.json in cwd"),
) -> None:
    """Remove Kyvvu's hooks from Claude Code settings."""
    output = Console(stderr=True, quiet=bool(ctx.meta.get("kyvvu.quiet", False)))
    if project:
        settings_path = Path.cwd() / ".claude" / "settings.json"
    else:
        settings_path = Path.home() / ".claude" / "settings.json"

    if not settings_path.exists():
        output.print("[yellow]No settings file found — nothing to uninstall.[/yellow]")
        return

    settings: dict[str, Any] = json.loads(settings_path.read_text(encoding="utf-8"))
    original = json.dumps(settings, sort_keys=True)
    hooks: dict[str, Any] = settings.get("hooks", {})

    for event_name in list(hooks.keys()):
        matchers: list[dict[str, Any]] = hooks.get(event_name, [])
        cleaned = _without_managed_hooks(matchers)
        if cleaned == matchers:
            continue
        if cleaned:
            hooks[event_name] = cleaned
        else:
            del hooks[event_name]

    if not hooks:
        settings.pop("hooks", None)

    if json.dumps(settings, sort_keys=True) != original:
        settings_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    output.print(f"[green]Hooks removed[/green] from {settings_path}")

    # A user-level removal is also the moment to clear out the retired
    # per-user service an earlier release installed: the launchd agent /
    # systemd unit would otherwise keep the removed resident application
    # crash-looping. A ``--project`` removal only unwires one project.
    if not project:
        from kyvvu_claude import service

        try:
            service.stop_and_uninstall()
        except service.ServiceError as exc:
            output.print(f"[yellow]Could not remove the retired sidecar service: {exc}[/yellow]")


# ---------------------------------------------------------------------------
# hook (called by Claude Code)
# ---------------------------------------------------------------------------


@app.command(name="hook", hidden=True)
def hook_command() -> None:
    """Hook entry point — reads JSON from stdin, writes JSON to stdout."""
    run_hook()


# ---------------------------------------------------------------------------
# set / status
# ---------------------------------------------------------------------------

_SET_FIELDS = {
    "enforce": "enforce",
    "fail-mode": "fail_mode",
    "log-location": "log_location",
    "log-format": "log_format",
    "incident-location": "incident_location",
    "incident-format": "incident_format",
    "environment": "environment",
    "owner": "owner_id",
    "agent-key": "agent_key",
    "api-key": "api_key",
    "api-url": "api_url",
    "template-file": "template_file",
    "serve-idle-exit-seconds": "serve_idle_exit_seconds",
}


def _validate_template_file(path: str) -> None:
    """Load *path* as a behavior template, raising the load error if it fails.

    A configured ``template_file`` replaces the built-in template, so a bad
    file must be caught where it is set rather than on the first governed tool
    call. An empty value (the built-in) needs no check.

    Args:
        path: The template path being configured.

    Raises:
        typer.BadParameter: When the file cannot be loaded as a template.
    """
    if not path:
        return
    from kyvvu_templates import BehaviorTemplate

    try:
        BehaviorTemplate.from_path(path)
    except Exception as exc:  # noqa: BLE001 — any load failure is a bad file
        raise typer.BadParameter(f"template file cannot be loaded: {exc}")


@app.command("set")
def set_option(name: str, value: str) -> None:
    """Set one Claude integration option in the saved configuration."""
    field = _SET_FIELDS.get(name)
    if field is None:
        raise typer.BadParameter(f"unknown option {name!r}; choose from {', '.join(_SET_FIELDS)}")
    if name == "enforce":
        if value.lower() not in ("true", "false"):
            raise typer.BadParameter("enforce must be true or false")
        parsed: str | bool | int = value.lower() == "true"
    elif name == "serve-idle-exit-seconds":
        if not value.strip().isdigit() or int(value) <= 0:
            raise typer.BadParameter(f"{name} must be a positive whole number")
        parsed = int(value)
    else:
        parsed = value.strip()
        if name == "fail-mode" and parsed not in ("open", "closed"):
            raise typer.BadParameter("fail-mode must be open or closed")
        if name == "environment" and parsed not in _ENVIRONMENTS:
            raise typer.BadParameter(f"environment must be one of {', '.join(_ENVIRONMENTS)}")
        if name in ("log-format", "incident-format") and parsed not in ("", "kv", "json", "otlp"):
            raise typer.BadParameter(f"{name} must be kv, json or otlp")
        if name in ("agent-key", "api-key", "api-url") and not parsed:
            raise typer.BadParameter(f"{name} must not be empty")
        if name == "template-file":
            _validate_template_file(str(parsed))
    cfg = config_mod.load()
    setattr(cfg, field, parsed)
    config_mod.save(cfg)
    if name in ("fail-mode", "enforce"):
        # Keep the thin hook client's files in step with the saved
        # configuration, so a change takes effect without reinstalling hooks.
        _write_client_settings(cfg)
    console.print(f"Updated {name}.")


def _effective_log_display(cfg: config_mod.Config) -> str:
    """Format the effective log location for display."""
    loc = cfg.effective_log_location
    if loc is None:
        return "disabled"
    if loc == "stdout":
        return "stdout (local stderr)"
    return loc


def _effective_incident_display(cfg: config_mod.Config) -> str:
    """Format the effective incident location for display."""
    loc = cfg.effective_incident_location
    if loc is None:
        return "disabled"
    if loc == "stdout":
        return "stdout (local stderr)"
    return loc


def _applying(cfg: config_mod.Config) -> str:
    """Name what is done with loaded policies under the configured mode.

    ``enforcing`` only when violations are actually blocked. In monitor mode
    the policies are evaluated and violations recorded, and calling that
    "enforcing" next to ``Mode: monitor`` read as a contradiction.

    Args:
        cfg: Current configuration.

    Returns:
        ``"enforcing"`` or ``"evaluating"``.
    """
    return "enforcing" if cfg.enforce else "evaluating"


def _mode_display(cfg: config_mod.Config) -> str:
    """Format the enforcement mode, with what it means, for ``status``."""
    if cfg.enforce:
        return "[red]enforce[/red] (violations are blocked)"
    return "[yellow]monitor[/yellow] (violations are logged, not blocked)"


def _policy_source_display(cfg: config_mod.Config) -> str:
    """Name the policy source in force, for ``status``.

    Follows the engine's precedence: a registered agent (``api_key`` +
    ``agent_key``) fetches from the platform and a configured ``policy_file`` is
    ignored; an unregistered agent with a ``policy_file`` enforces that bundled
    manifest offline (``--local`` setup). The two are the only shapes
    ``kyvvu-claude setup`` writes.
    """
    registered = bool(cfg.api_key and cfg.agent_key and cfg.agent_id)
    if registered:
        return f"[cyan]platform[/cyan] ({cfg.api_url})"
    if cfg.policy_file:
        return f"[cyan]local manifest[/cyan] ({cfg.policy_file}) — offline, no account"
    return "[yellow](none configured)[/yellow]"


@contextlib.contextmanager
def _engine_notices_silenced() -> Iterator[None]:
    """Keep the engine's own stderr notices out of a CLI report.

    ``status`` and ``refresh`` load the cache into a real ``KyvvuRunner`` so
    their verdict is the hooks' verdict, and that runner announces what it
    found as an agent would: a ``KYVVU: 0 policies in effect ...`` line, which
    printed above the report's own Enforcement line and, with nothing cached
    after a refusal, named a generic failure where the report names the
    upgrade. The report already carries the diagnosis, so for this load only
    the engine's logger is raised above CRITICAL and stderr is dropped -- the
    same treatment ``kyvvu doctor`` gives its probe. The hooks' runners
    are untouched.
    """
    engine_logger = logging.getLogger("kyvvu_engine")
    previous_level = engine_logger.level
    engine_logger.setLevel(logging.CRITICAL + 1)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            yield
    finally:
        engine_logger.setLevel(previous_level)


def _print_refresh_result(result: RefreshResult) -> None:
    """Report what a refresh achieved, and what is enforced as a result.

    Three separate facts, which a single "failed / N loaded" message conflated
    into one wrong sentence apiece:

    - A **fetch failure** with a usable cache still enforces. Announcing "NOT
      ENFORCING until a refresh succeeds" there was simply false, and an
      enforcement product that cries wolf trains people to ignore the one
      message that matters — so the surviving cache's own load state decides
      the wording.
    - A **cache-write failure** after a successful fetch is neither a success
      nor a fetch failure. It used to be reported as the latter, sending the
      user to check their network for an unwritable directory.
    - "The failure has been recorded" is only printed when it actually was.

    Args:
        result: What :func:`~kyvvu_claude.session_handlers._refresh_policies` returned.
    """
    from kyvvu_claude import evaluation, policy_cache, policy_state

    if result.fetched and result.persisted:
        if result.count == 0:
            console.print(
                "[yellow]Policies: none configured for this agent — nothing "
                "will be enforced until a policy or manifest is assigned."
                "[/yellow]"
            )
        else:
            console.print(f"[green]Refreshed:[/green] {result.count} policies loaded.")
        return

    if result.fetched and not result.persisted:
        console.print(
            f"[bold red]Policies fetched but NOT cached[/bold red] — "
            f"{result.count} policies came back and could not be written to "
            f"disk. {result.error}"
        )
        console.print(
            "[yellow]The fetch itself is fine: this is a filesystem problem. "
            "Hooks read policy from that file, so nothing will be enforced "
            "(and tool calls are DENIED in enforce mode) until the config "
            "directory is writable.[/yellow]"
        )
        return

    console.print(f"[red]Policy refresh failed:[/red] {result.error}")
    if result.persisted:
        console.print(
            "[yellow]The failure has been recorded, so sessions will report "
            "it rather than reporting an empty policy set.[/yellow]"
        )
    else:
        console.print(
            "[yellow]The failure could NOT be recorded either — the cache "
            "file is unwritable or unreadable.[/yellow]"
        )

    # Whether this matters depends entirely on what survived in the cache.
    cfg = config_mod.load()
    runner = evaluation.build_runner(cfg)
    try:
        envelope = policy_cache.read()
    except ValueError as exc:
        outcome = policy_state.unreadable_cache(policy_cache.cache_path(), exc)
    else:
        with _engine_notices_silenced():
            outcome = policy_state.load_from_cache(
                runner,
                envelope,
                agent_id=cfg.agent_id,
                max_age_seconds=float(runner.settings.policy_cache_max_age_seconds),
                trusted=result.persisted,
            )
    if outcome.governed:
        console.print(
            f"[yellow]Still {_applying(cfg)} {outcome.status.policy_count} policies "
            f"from the cache[/yellow] — they may be older than the platform's."
        )
    else:
        console.print(
            f"[bold red]NOT ENFORCING[/bold red] — "
            f"{policy_state.enforcement_warning(outcome)}"
        )


def _print_policy_agent(cfg: config_mod.Config, envelope: Any) -> None:
    """Print which agent the cached policy set is for, and flag a mismatch.

    The hooks evaluate under ``cfg.agent_id``, and none of an agent-specific
    policy served for another agent applies to it. The comparison is the one
    :func:`~kyvvu_claude.policy_state.load_from_cache` makes, so this line and
    the enforcement verdict below it cannot disagree.

    Args:
        cfg: Current configuration.
        envelope: The :class:`~kyvvu_claude.policy_cache.PolicyCacheEnvelope`.
    """
    from kyvvu_claude import policy_state
    from kyvvu_claude.policy_cache import named_agent_ids

    named = sorted({envelope.agent_id, *named_agent_ids(envelope.policies)} - {None})
    shown = ", ".join(named) if named else "(no agent named: workspace-wide policies only)"
    mismatch = policy_state.agent_mismatch(cfg.agent_id, named)
    if mismatch is None:
        console.print(f"  Policies for: {shown}")
        return
    console.print(
        f"  Policies for: {shown} [bold red]MISMATCH[/bold red] — this "
        f"config names agent_id {cfg.agent_id or '(none)'}. Run 'kyvvu-claude setup' "
        "to register this machine again and fetch its policies."
    )


def _print_enforcement(cfg: config_mod.Config) -> None:
    """Print the cached policy count and whether anything is being enforced.

    The state is derived by loading the cache into a real ``KyvvuRunner``, the
    same way the ``PreToolUse`` hook does
    (:func:`kyvvu_claude.policy_state.load_from_cache`), rather than by
    re-deriving it from the file here. That is deliberate: a diagnostic that
    computes the verdict its own way is a diagnostic that can disagree with the
    thing it is diagnosing. Going through the runner also catches a cache
    holding a policy the engine refuses to load, which no amount of
    counting JSON objects can see.

    Args:
        cfg: Current configuration.
    """
    from kyvvu_engine import PolicyLoadState, StaleCause

    from kyvvu_claude import evaluation, policy_cache, policy_state

    runner = evaluation.build_runner(cfg)
    try:
        envelope = policy_cache.read()
    except ValueError as exc:
        outcome = policy_state.unreadable_cache(policy_cache.cache_path(), exc)
        console.print(f"  Policies:     [red]cache unreadable[/red] ({exc})")
        console.print(
            f"  Enforcement:  [bold red]NOT ENFORCING[/bold red] "
            f"({policy_state.label(outcome.state)}) — "
            f"{policy_state.enforcement_warning(outcome)}"
        )
        return

    if cfg.policy_file:
        console.print(f"  Policies:     {len(envelope.policies)} local")
        console.print(f"  Manifest:     {cfg.policy_file}")
    else:
        console.print(f"  Policies:     {len(envelope.policies)} cached")
        _print_policy_agent(cfg, envelope)

    with _engine_notices_silenced():
        outcome = policy_state.load_from_cache(
            runner,
            envelope,
            agent_id=cfg.agent_id,
            max_age_seconds=float(runner.settings.policy_cache_max_age_seconds),
        )
    state = outcome.state
    if outcome.unavailable:
        console.print(
            f"  Enforcement:  [bold red]NOT ENFORCING[/bold red] "
            f"({policy_state.label(state)}) — "
            f"{policy_state.enforcement_warning(outcome)}"
        )
    elif not outcome.governed:
        stale = " from a cache that could not be refreshed" if outcome.stale_answer else ""
        console.print(
            f"  Enforcement:  [yellow]nothing to enforce[/yellow] "
            f"({policy_state.label(state)}) — no policies are configured for "
            f"this agent{stale}, so no tool call is being checked."
        )
    elif (
        state is PolicyLoadState.stale_cache
        and outcome.status.stale_cause is StaleCause.client_upgrade_required
    ):
        # The cause and the remedy, as the SessionStart banner and the
        # troubleshooting table give them: "the last fetch did not
        # succeed" sent people to the network for a version problem.
        console.print(
            f"  Enforcement:  [yellow]{_applying(cfg)} {outcome.status.policy_count} "
            f"policies from an unrefreshed cache[/yellow] — UPGRADE REQUIRED: "
            f"the platform refused this kyvvu-claude as too old, so they will "
            f"not be refreshed. {policy_state.upgrade_remedy()}"
        )
    elif state is PolicyLoadState.stale_cache:
        console.print(
            f"  Enforcement:  [yellow]{_applying(cfg)} {outcome.status.policy_count} "
            f"policies from an unrefreshed cache[/yellow] — the last fetch did "
            f"not succeed, so the set may be older than the platform's."
        )
    else:
        console.print(
            f"  Enforcement:  [green]{_applying(cfg)} {outcome.status.policy_count} "
            f"policies[/green]"
            + ("" if cfg.enforce else " (monitor mode: violations are logged, not blocked)")
        )



def _command_program_exists(command: object) -> bool:
    """Whether the program a hook command starts is an executable that exists.

    A command naming a missing script is not a hook: Claude Code would run it,
    get exit 127 and govern nothing, so it must not count as installed.
    """
    if not isinstance(command, str):
        return False
    try:
        argv = shlex.split(command)
    except ValueError:
        return False
    if not argv:
        return False
    program = Path(argv[0])
    if program.is_absolute():
        return program.is_file() and os.access(program, os.X_OK)
    return shutil.which(argv[0]) is not None


def _missing_hook_events(settings_path: Path) -> list[str]:
    """Return installed event names without a runnable, unrestricted Kyvvu command hook."""
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}

    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    if not isinstance(hooks, dict):
        hooks = {}

    missing = []
    for event_name in _HOOK_TIMEOUTS:
        matchers = hooks.get(event_name, [])
        if not isinstance(matchers, list) or not any(
            isinstance(matcher, dict)
            and matcher.get("matcher") == ""
            and isinstance(matcher.get("hooks"), list)
            and any(
                isinstance(hook, dict)
                and hook.get("type") == "command"
                and _is_managed_command(hook.get("command"))
                and _command_program_exists(hook.get("command"))
                for hook in matcher["hooks"]
            )
            for matcher in matchers
        ):
            missing.append(event_name)
    return missing


def _hook_settings_paths() -> tuple[Path, Path]:
    """Return the user and current-project settings files hooks install into."""
    return (
        Path.home() / ".claude" / "settings.json",
        Path.cwd() / ".claude" / "settings.json",
    )


def _uninstalled_hook_events() -> list[str]:
    """Return the events wired neither at user level nor for the current project.

    Claude Code merges user and project hooks, so an event installed with
    ``hooks install --project`` governs sessions started in that project.
    """
    user, project = _hook_settings_paths()
    missing_in_project = set(_missing_hook_events(project))
    return [event for event in _missing_hook_events(user) if event in missing_in_project]


@app.command()
def status() -> None:
    """Show current kyvvu-claude status."""
    cfg = config_mod.load()

    console.print("[bold]kyvvu-claude status[/bold]\n")
    console.print(f"  Initialized:  {'[green]yes[/green]' if cfg.is_initialized else '[red]no[/red]'}")
    console.print(f"  Agent ID:     {cfg.agent_id or '(not registered)'}")
    console.print(f"  Agent key:    {cfg.agent_key}")
    owner = registered_owner_id(cfg, config_mod.CONFIG_DIR)
    console.print(f"  Owner:        {owner or '(not recorded; the platform uses the API key owner)'}")
    console.print(f"  Environment:  {cfg.environment}")
    console.print(f"  API URL:      {cfg.api_url}")
    console.print(f"  Log location: {_effective_log_display(cfg)}")
    console.print(f"  Log format:   {cfg.log_format}")
    console.print(f"  Incident location: {_effective_incident_display(cfg)}")
    console.print(f"  Incident format:   {cfg.effective_incident_format}")
    console.print(f"  API key:      {cfg.masked_api_key()}")
    console.print(f"  Mode:         {_mode_display(cfg)}")
    console.print(f"  Fail mode:    {cfg.fail_mode}")
    console.print(f"  Policy source: {_policy_source_display(cfg)}")

    # Policy cache info, and — the point of non-enforcement reporting — whether any of it is
    # actually in force.
    _print_enforcement(cfg)

    # Active sessions
    sessions_dir = config_mod.CONFIG_DIR / "sessions"
    if sessions_dir.exists():
        session_count = len(list(sessions_dir.glob("*.json")))
    else:
        session_count = 0
    console.print(f"  Sessions:     {session_count} active")

    problems = permission_problems(config_mod.CONFIG_DIR)
    if problems:
        console.print(f"  Permissions:  [red]{len(problems)} insecure path(s)[/red]")
        for problem in problems:
            console.print(f"    [red]{problem}[/red]")
    else:
        console.print("  Permissions:  [green]private (0600 files, 0700 directories)[/green]")

    from kyvvu_claude.diagnostics import serve_failure, serve_information

    failure = serve_failure(cfg, config_mod.CONFIG_DIR) if cfg.is_initialized else None
    information = serve_information(config_mod.CONFIG_DIR) if cfg.is_initialized else ""
    console.print(f"  Serve:        FAIL: {failure}" if failure else f"  Serve:        {information or 'OK'}")

    # Every installed event needs an unrestricted command hook.
    missing_events = _uninstalled_hook_events()
    if missing_events:
        console.print("  Hooks:        [red]incomplete[/red]")
        for event_name in missing_events:
            console.print(f"    [red]{event_name}: missing or not wired to a kyvvu-claude script that exists[/red]")
        raise typer.Exit(exit_codes.ERROR)
    console.print("  Hooks:        [green]installed[/green]")
    if failure:
        raise typer.Exit(exit_codes.ERROR)


# ---------------------------------------------------------------------------
# policies
# ---------------------------------------------------------------------------


@app.command()
def policies() -> None:
    """Display cached policies as a table."""
    cached = _read_cache_or_report()
    if not cached:
        console.print("[yellow]No policies cached. Run 'kyvvu-claude refresh' or 'kyvvu-claude setup'.[/yellow]")
        return

    table = Table(title="Cached Policies")
    table.add_column("Name", style="cyan")
    table.add_column("Rule", style="magenta")
    table.add_column("Enforcement Point")
    table.add_column("Severity")
    table.add_column("Enabled")

    for p in cached:
        table.add_row(
            p.get("name", "?"),
            p.get("rule_type", "?"),
            p.get("enforcement_point", "?"),
            p.get("severity", "?"),
            str(p.get("enabled", True)),
        )

    console.print(table)


# ---------------------------------------------------------------------------
# refresh
# ---------------------------------------------------------------------------


@app.command()
def refresh() -> None:
    """Force policy refresh from the API."""
    cfg = config_mod.load()
    if not cfg.is_initialized:
        console.print("[red]Not initialized. Run 'kyvvu-claude setup' first.[/red]")
        raise typer.Exit(exit_codes.ERROR)

    result = _refresh_policies(cfg)
    _print_refresh_result(result)
    if not (result.fetched and result.persisted):
        raise typer.Exit(exit_codes.ERROR)
