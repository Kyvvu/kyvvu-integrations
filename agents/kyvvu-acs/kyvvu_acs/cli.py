# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""``kyvvu acs serve`` — run the ACS Guardian over HTTP.

The Guardian is one FastAPI app serving ``POST /acs`` (JSON-RPC) and
``GET /health`` on ``127.0.0.1:8787`` by default. :func:`build_guardian` is the
reusable builder the end-to-end tests drive in-process; :func:`serve` wraps it,
resolves policy sources exactly as ``kyvvu-serve`` does, and hands the app to
uvicorn.

Policy sources mirror ``kyvvu-serve`` (#426): a local manifest
(``--policy-file``, repeatable / comma-separated), the packaged example,
or the platform (``--api-key`` alone — ``--api-url`` and ``--agent-key`` have
defaults and the Guardian self-registers the agent). Without a key the
packaged example is the default local policy source. The posture flags are
ACS-specific: ``--on-decision-failure`` (default ``deny`` — fail CLOSED),
``--allow-unsigned``, and ``--ask`` (resolve an approval gate as an ``ask``;
off by default, so a gate-only block is denied with ``approver_unavailable``).
"""

from __future__ import annotations

import getpass
import platform
from dataclasses import replace
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, List, Optional

import typer

from kyvvu_acs import exit_codes
from kyvvu_acs.acs.config import OnDecisionFailure
from kyvvu_acs.settings import Settings

if TYPE_CHECKING:  # pragma: no cover - import only for type checking.
    from fastapi import FastAPI
    from kyvvu_engine import KyvvuRunner, KyvvuSettings


app = typer.Typer(
    name="acs",
    help="Run the Kyvvu Guardian for the OWASP Agent Control Standard (ACS).",
    no_args_is_help=True,
)

@app.callback()
def main() -> None:
    """Run the standalone ACS commands or the installed CLI plugin."""


class _RegistrationFailed(Exception):
    """A platform self-registration attempt did not succeed."""


def guardian_methods_evaluated() -> set[str]:
    """The ACS methods this Guardian evaluates, for the handshake intersection.

    Derived: a ``steps/*`` method is evaluated when it is decision-eligible in
    the wire-layer hook table AND its tail is not on ``IGNORED_METHODS``. A
    change to either table moves this set with it. The wrapped
    ``protocols/MCP/*`` namespace is evaluated whole: the template maps every
    MCP method, so leaving it out would make each MCP call allow-by-default
    for the client.
    """
    from kyvvu_acs.acs.hooks import MCP_NAMESPACE, STEP_METHODS, is_decision_eligible
    from kyvvu_acs.mapping import IGNORED_METHODS

    return {
        method
        for method in STEP_METHODS
        if is_decision_eligible(method) and method[len("steps/"):] not in IGNORED_METHODS
    } | {MCP_NAMESPACE}


def _flag_policy_files(policy_file: Optional[List[str]]) -> str:
    """Join ``--policy-file`` values into the ``KV_POLICY_FILE`` shape."""
    from kyvvu_engine import PATH_LIST_SEPARATOR, split_path_list

    given: List[str] = []
    for value in policy_file or []:
        given.extend(split_path_list(value))
    joined: str = PATH_LIST_SEPARATOR.join(given)
    return joined


def _self_register(settings: Settings, runner_settings: "KyvvuSettings | None" = None) -> str:
    """Self-register this Guardian's agent with the platform; return its agent id.

    Mirrors ``kyvvu_claude.agent.register_agent``: builds a ``PlatformClient``
    from the settings, declares the tools the ACS template recognises, and
    registers under the derived (or supplied) agent key. Assign manifests
    from the platform catalogue to configure enforcement. The agent key is
    stable, so a repeat registration is idempotent.
    The returned platform ``agent_id`` is what the Guardian records under, so a
    harness's own ``metadata.agent_id`` need not match it.

    Returns:
        The platform-assigned ``agent_id`` for this Guardian's agent.

    Raises:
        _RegistrationFailed: When the API rejects the key, is unreachable,
            refuses a client that is too old, or returns no ``agent_id``. The
            caller turns this into a clean ``typer.Exit``, never a traceback.
    """
    from kyvvu_engine import (
        AgentProfile,
        KyvvuClientUpgradeRequired,
        KyvvuConfigError,
        KyvvuSettings,
        PlatformClient,
    )

    from kyvvu_acs.mapping import declared_tool_names

    hostname = platform.node().split(".")[0]
    username = getpass.getuser()
    profile = AgentProfile(
        name=f"ACS Guardian ({settings.agent_key})",
        purpose="OWASP ACS runtime governance via the Kyvvu Guardian",
        declared_tools=declared_tool_names(),
        metadata={
            "integration": "kyvvu-acs",
            "hostname": hostname,
            "username": username,
        },
        store_metadata=True,
    )
    client = PlatformClient(runner_settings or KyvvuSettings(
        api_url=settings.api_url,
        api_key=settings.api_key or "",
        agent_key=settings.agent_key,
        environment=settings.environment,
    ))
    try:
        registration = client.register_agent(profile, risk_classification="limited")
    except (PlatformClient.APIError, KyvvuClientUpgradeRequired, KyvvuConfigError) as exc:
        raise _RegistrationFailed(str(exc)) from exc
    agent_id = getattr(registration, "agent_id", None)
    if not isinstance(agent_id, str) or not agent_id:
        raise _RegistrationFailed("the platform did not return an agent_id")
    return agent_id


def _build_runner(settings: Settings) -> tuple["KyvvuRunner", str]:
    """Use only assigned policies with a key, or a local manifest without one."""
    from kyvvu_engine import KyvvuRunner, KyvvuSettings, PolicyLoadError, load_manifest_policies

    from kyvvu_acs.mapping import declared_tool_names

    if settings.api_key:
        runner_settings = KyvvuSettings(
            log_location="auto", api_url=settings.api_url,
            api_key=settings.api_key, agent_key=settings.agent_key, policy_file="",
            declared_tools=declared_tool_names(),
        )
        try:
            agent_id = _self_register(settings, runner_settings)
        except _RegistrationFailed as exc:
            typer.echo(f"Error: could not register the ACS Guardian at {settings.api_url}: {exc}", err=True)
            raise typer.Exit(exit_codes.ERROR) from exc
        return KyvvuRunner(settings=runner_settings), agent_id

    path = settings.policy_file or str(resources.files("kyvvu_acs") / "manifests" / "acs-guardian.yaml")
    try:
        load_manifest_policies(path)
    except PolicyLoadError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(exit_codes.ERROR) from exc
    return KyvvuRunner(
        log_location="none", policy_file=path, policies=None,
        api_url="", api_key="", agent_key="",
    ), ""


def _build_template_overlay(template_path: Path) -> Any:
    """Build the merged template for a ``--template`` overlay.

    The overlay's rules win under first-match-wins. The merge itself lives in
    the mapper (overlay rules first); the CLI only reads the file.

    Raises:
        typer.Exit: When the overlay file cannot be read or is malformed.
    """
    import yaml

    from kyvvu_acs.mapping import merge_overlay_template

    try:
        overlay = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        typer.echo(f"Error: cannot read --template {template_path}: {exc}", err=True)
        raise typer.Exit(exit_codes.ERROR)
    if not isinstance(overlay, dict):
        typer.echo(f"Error: --template {template_path} is not a mapping", err=True)
        raise typer.Exit(exit_codes.ERROR)
    try:
        return merge_overlay_template(overlay)
    except ValueError as exc:
        typer.echo(f"Error: --template {template_path} is invalid: {exc}", err=True)
        raise typer.Exit(exit_codes.ERROR)


def build_guardian(
    settings: Settings,
    *,
    agent_id: str = "",
) -> "FastAPI":
    """Build the ACS Guardian FastAPI app from *settings*.

    Builds a ``KyvvuRunner`` from the policy sources, applies a ``--template``
    overlay when set, computes the handshake ``methods_evaluated`` set, and
    returns :func:`~kyvvu_acs.acs.server.create_app` wired to a
    :class:`~kyvvu_acs.guardian.KyvvuGuardian`.

    Raises:
        typer.Exit: On an unloadable source, an unusable overlay, or no source.
    """
    from kyvvu_acs.acs.server import create_app
    from kyvvu_acs.guardian import KyvvuGuardian

    template = (
        _build_template_overlay(settings.template_path)
        if settings.template_path is not None
        else None
    )
    runner, registered_agent_id = _build_runner(settings)
    # Platform mode pins the Guardian to the agent it registered (tied to the
    # API key): it records under that agent_id and treats the agent_id an ACS
    # harness declares as advisory. A local source has no registered agent, so
    # the Guardian binds to the agent each envelope names (and refuses a second).
    if settings.api_key:
        from kyvvu_engine import PolicyLoadState

        runner.ensure_policies()
        if runner.policy_status().load_state is PolicyLoadState.unavailable:
            runner.stop()
            typer.echo("Error: platform policies unavailable and no cached set; Guardian cannot start.", err=True)
            raise typer.Exit(exit_codes.ERROR)
    guardian = KyvvuGuardian(
        runner,
        agent_id=agent_id or registered_agent_id,
        pin_agent=bool(registered_agent_id),
        environment=settings.environment,
        template=template,
        approver_timeout_seconds=settings.approver_timeout_seconds,
        approver_capable=settings.approver_capable,
    )
    return create_app(
        guardian,
        settings.to_wire_config(),
        methods_evaluated=guardian_methods_evaluated(),
    )


@app.command()
def setup(
    ctx: typer.Context,
    api_key: Optional[str] = typer.Option(None, "--api-key", envvar="KV_API_KEY", show_default=False),
    api_url: Optional[str] = typer.Option(None, "--api-url", envvar="KV_API_URL"),
) -> None:
    """Save platform credentials for subsequent Guardian runs."""
    from kyvvu_acs.settings import save_credentials
    saved = Settings.from_env()
    key = api_key or saved.api_key
    host_url = ctx.meta.get("kyvvu.api_url")
    default_url = host_url() if not key and callable(host_url) else saved.api_url
    url = (api_url or default_url).rstrip("/")
    if not key:
        provider = ctx.meta.get("kyvvu.connect")
        if callable(provider):
            key = provider(api_url=url, agent_key=saved.agent_key)
        else:
            typer.echo("Run kyvvu connect to get an API key.")
            key = typer.prompt("API key", hide_input=True)
    key = key.strip()
    if not key:
        typer.echo("An API key is required. Run kyvvu connect.", err=True)
        raise typer.Exit(exit_codes.AUTH_REQUIRED)
    try:
        save_credentials(key, url, saved.agent_key)
    except OSError:
        typer.echo("Could not save ACS credentials.", err=True)
        raise typer.Exit(exit_codes.ERROR) from None
    typer.echo("Saved ACS platform credentials. Run kyvvu-acs serve to start the Guardian.")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address (loopback by default)."),
    port: int = typer.Option(8787, "--port", help="Bind port for POST /acs."),
    policy_file: Optional[List[str]] = typer.Option(
        None, "--policy-file",
        help="Manifest YAML to enforce. Repeatable; each value may be comma-separated.",
    ),
    api_url: Optional[str] = typer.Option(
        None, "--api-url", envvar="KV_API_URL", show_default=False,
        help="Kyvvu platform API URL (platform-policy mode). Optional; "
             "defaults to https://platform.kyvvu.com.",
    ),
    api_key: Optional[str] = typer.Option(
        None, "--api-key", envvar="KV_API_KEY", show_default=False,
        help="Bearer API key (platform-policy mode). On its own it selects the "
             "platform source. Prefer KV_API_KEY over the flag.",
    ),
    agent_key: Optional[str] = typer.Option(
        None, "--agent-key", envvar="KV_AGENT_KEY", show_default=False,
        help="Agent key to register under and whose policies to fetch. "
             "Optional; defaults to a stable acs-<host>-<user> key.",
    ),
    template: Optional[Path] = typer.Option(
        None, "--template", help="A template overlay YAML (deep-merged, overlay rules first)."
    ),
    on_decision_failure: str = typer.Option(
        "deny", "--on-decision-failure",
        help="What to answer when a decision cannot be produced: deny (fail closed) or proceed (fail open).",
    ),
    allow_unsigned: bool = typer.Option(
        False, "--allow-unsigned",
        help="Accept unsigned envelopes (the reference shims emit no signature).",
    ),
    ask: bool = typer.Option(
        False, "--ask",
        help="Resolve an approval gate as an ask; off by default, so a gate-only block is denied.",
    ),
) -> None:
    """Start the ACS Guardian over HTTP for one agent.

    Policy sources mirror ``kyvvu-serve``: ``--policy-file`` (repeatable),
    the packaged example, or the platform via ``--api-key`` alone (``--api-url`` and
    ``--agent-key`` default and are optional; the Guardian self-registers the
    agent). With no source named the command exits with the three-option
    message.
    """
    import uvicorn

    if on_decision_failure not in ("deny", "proceed"):
        raise typer.BadParameter("--on-decision-failure must be 'deny' or 'proceed'")
    posture: OnDecisionFailure = "proceed" if on_decision_failure == "proceed" else "deny"

    if template is not None and not template.exists():
        typer.echo(f"Error: --template file not found: {template}", err=True)
        raise typer.Exit(exit_codes.ERROR)

    try:
        base_settings = Settings.from_env()
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(exit_codes.ERROR)

    resolved_policy_file = _flag_policy_files(policy_file)
    # The platform source needs only an API key; the agent key is always
    # present (the settings default derives it when --agent-key is absent).

    # Resolve --api-url against the settings default rather than passing a None
    # that would override it. --agent-key stays optional (unset -> derived).
    resolved_api_url = api_url or base_settings.api_url
    resolved_agent_key = agent_key or base_settings.agent_key

    # With no secret and no --allow-unsigned, every request fails -32004; refuse
    # to start and name both ways out.
    if not base_settings.hmac_secrets and not allow_unsigned:
        typer.echo(
            "Error: no HMAC secret configured and --allow-unsigned not set. Set "
            "KV_ACS_HMAC_SECRETS=key_id=hexsecret, or pass --allow-unsigned to "
            "accept unsigned envelopes (the reference shims emit no signature).",
            err=True,
        )
        raise typer.Exit(exit_codes.ERROR)

    settings = replace(
        base_settings,
        host=host,
        port=port,
        on_decision_failure=posture,
        allow_unsigned=allow_unsigned,
        approver_capable=ask,
        policy_file=resolved_policy_file,
        api_url=resolved_api_url,
        api_key=api_key or base_settings.api_key,
        agent_key=resolved_agent_key,
        template_path=template,
    )

    app_instance = build_guardian(settings)

    typer.echo("kyvvu acs serve — ACS Guardian")
    if settings.policy_file:
        typer.echo(f"  Policies:  {settings.policy_file} (local manifest, no credentials)")
    elif not settings.api_key:
        typer.echo("  Policies:  packaged ACS Guardian example (local, no credentials)")
    else:
        typer.echo(f"  API:       {settings.api_url}")
        typer.echo(f"  Agent:     {settings.agent_key}")
    if not settings.api_key:
        typer.echo("  Trace:     local .acs/ only (no platform credentials).")
    else:
        typer.echo("  Trace:     shipped to the platform (the agent's workspace) and local .acs/.")
    if settings.template_path is not None:
        typer.echo(f"  Template:  {settings.template_path} (overlay, rules first)")

    if settings.on_decision_failure == "deny":
        typer.echo("  Posture:   fail CLOSED — a decision that cannot be produced is DENIED.")
    else:
        typer.echo(
            "  Posture:   fail OPEN (--on-decision-failure proceed) — a decision that "
            "cannot be produced is ALLOWED through."
        )
    if settings.approver_capable:
        typer.echo("  Approval:  --ask — a gate-only block is answered ASK (human approver).")
    else:
        typer.echo("  Approval:  gate-only blocks are DENIED (approver_unavailable); pass --ask to prompt.")
    if settings.allow_unsigned:
        typer.echo("  WARNING:   --allow-unsigned — unsigned envelopes are accepted and nothing is signed back.")
    typer.echo(f"  Endpoints: http://{host}:{port}/acs (POST), http://{host}:{port}/health (GET)")

    uvicorn.run(app_instance, host=host, port=port)


def _can_build_guardian() -> tuple[bool, str]:
    """Report whether a Guardian can be built from the example source alone."""
    try:
        build_guardian(Settings())
    except Exception as exc:  # noqa: BLE001 - a diagnostic reports, never raises.
        return False, f"Guardian build failed: {exc}"
    return True, "Guardian builds (example source, offline)"


def status() -> str:
    """Summarize the ACS Guardian's readiness for ``kyvvu status``."""
    ok, detail = _can_build_guardian()
    return detail if ok else f"not ready — {detail}"


def doctor() -> dict[str, str]:
    """Report whether the ACS Guardian can be built, for ``kyvvu doctor``."""

    ok, detail = _can_build_guardian()
    if ok:
        return dict(name="ACS", status="ok", detail=detail)
    return dict(
        name="ACS",
        status="fail",
        detail=detail,
        remedy="Check that kyvvu-engine and the packaged example are installed.",
    )
