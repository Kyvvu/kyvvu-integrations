# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""``kyvvu try`` — enforcement with no account, no API key and no network (#426).

The acquisition unlock. Before this command, the first thing a prospective user
could try was nothing: evaluating a single policy needed an account, a minted
API key, a registered agent and an assigned manifest, even though the
evaluation core needs no credentials at all. ``kyvvu try`` is the path from
``pip install`` to a visible ``block``.

What it runs
------------
A behaviour path — the demo one by default, or the user's own from
``--steps`` — against a local policy set: the decorator package's example manifest,
or one or more manifest YAML files named with ``--manifest``. It prints the
decision, the risk score and the violated policy for every step, and then
demonstrates path-dependence by recording an approval gate and re-evaluating
the step that blocked.

Offline by construction, not by configuration
---------------------------------------------
The runner is built with a **local** policy source
(:attr:`~kyvvu_engine.schemas.PolicySourceKind.local`) and
``log_location="none"``, and both are set here rather than read from the
environment. So ``kyvvu try`` cannot reach the network even for a user who has
``KV_API_KEY`` and ``KV_LOG_LOCATION`` exported — which matters, because the
claim being demonstrated is "no network", and a demo that silently used a
configured platform when one happened to be present would not be demonstrating
it. ``tests/cli/test_try_cmd.py`` installs an audit hook that fails the test on
any socket operation.

It is a real :class:`~kyvvu_engine.io.runner.KyvvuRunner`, though, not a
bespoke evaluation path: the same class an instrumented agent uses, loading
policies through the same ``_ensure_policies()`` dispatch and announcing an
empty or partly dropped set through the same #441 stderr signal. A trial that
ran on its own private code path would be demonstrating the trial rather than
the product.

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import json as json_module
from pathlib import Path
from typing import Any, Dict, List, NoReturn, Optional, Sequence, Tuple
from uuid import uuid4

import typer
from kyvvu_engine import (
    OfflineDecision, OfflineScenario, offline_decision_report, evaluate_offline_step,
    make_offline_behavior, open_offline_task, parse_offline_scenario,
)
from kyvvu_engine import KyvvuSettings, PolicyEngine, severity_effect
from kyvvu_engine import placeholder_warnings
from rich.console import Console
from rich.table import Table
from rich.text import Text

from importlib import resources
from kyvvu import trial_marker

# Retain the trial module's existing helpers while sharing their implementation.
_Decision = OfflineDecision
_Scenario = OfflineScenario
_evaluate = evaluate_offline_step
_open_trial_task = open_offline_task

console = Console()
# A second console for anything that must not land in ``--json``'s stdout.
err_console = Console(stderr=True)

# The agent the demo path belongs to. Mirrors the ``kyvvu init`` scaffold, so
# what a reader sees here is what that agent does.
_DEMO_AGENT_ID = "hello-kyvvu"
_DEMO_TASK_ID = "kyvvu-try"
_DEMO_RISK = "minimal"

# The four steps of the scaffolded demo, in order: allow, allow, warn, block.
#
# The third is a compliance finding: ``send_reply`` delivers the model's output
# to a person with no gate after the model call, so the EU AI Act set warns
# twice -- the content is not marked as AI-generated (Art. 50(2)) and nobody
# was told they are talking to an AI (Art. 50(1)). A warning does not stop the
# agent. The fourth is the security stop and the punchline: a ``step.exec``
# with no gate in front of it, which the OWASP set blocks (ASI05).
_DEMO_STEPS: Tuple[Dict[str, Any], ...] = (
    {
        "step_name": "fetch_user_data",
        "kind": "step.resource",
        "verb": "GET",
        "input": {"user_id": "user_123"},
    },
    {
        "step_name": "call_llm",
        "kind": "step.model",
        "input": {"prompt": "User Alice asks: What's the weather?"},
    },
    {
        "step_name": "send_reply",
        "kind": "step.message",
        "verb": "POST",
        "input": {"to": "alice@example.com", "body": "(mocked response)"},
    },
    {
        "step_name": "run_script",
        "kind": "step.exec",
        "input": {"code": "save_response('(mocked response)')"},
    },
)

# Every tool the demo path calls. The OWASP allowlist policy reads
# ``EvalContext.agent_allowed_tools`` — **not** the agent payload's
# ``declared_tools`` — and it fails closed: leave it unset and step one blocks
# on "Tool calls must be in the declared allowlist", and step four's block gets
# attributed to the allowlist instead of to OWASP ASI05, which destroys the
# demonstration. The SDK fills this in from ``declared_tools`` at registration;
# a direct caller has to supply it.
_DEMO_ALLOWED_TOOLS: Tuple[str, ...] = (
    "fetch_user_data",
    "call_llm",
    "send_reply",
    "run_script",
)

# The gate that clears a ``step_requires_gate`` block. A completed gate must
# carry output.decision="pass"; its kind names the reviewer.
_GATE_PROPERTIES: Dict[str, Any] = {"kind": "human"}
_GATE_OUTPUT: Dict[str, Any] = {"decision": "pass", "status": "success"}

# The single source of truth for the gate's decision, read back out of the
# output rather than restated: the rendered narrative quotes it, and a
# second literal is how the narrative starts lying about the gate it built.
_GATE_DECISION: str = str(_GATE_OUTPUT["decision"])

_DECISION_STYLES = {"allow": "green", "warn": "yellow", "block": "bold red"}



def _demo_scenario() -> _Scenario:
    """Return the bundled four-step demo path."""
    return _Scenario(
        agent_id=_DEMO_AGENT_ID,
        task_id=_DEMO_TASK_ID,
        risk_classification=_DEMO_RISK,
        allowed_tools=list(_DEMO_ALLOWED_TOOLS),
        steps=[dict(step) for step in _DEMO_STEPS],
        origin="bundled demo path",
    )


def _load_scenario(path: str) -> _Scenario:
    """Load the common offline steps format, reporting errors at the CLI boundary."""
    import sys
    try:
        raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        return parse_offline_scenario(raw, path)
    except (OSError, ValueError) as exc:
        return _fail(str(exc))


def _make_behavior(scenario: _Scenario, step: Dict[str, Any]) -> Any:
    try:
        return make_offline_behavior(scenario, step)
    except ValueError as exc:
        return _fail(str(exc))


def _fail(message: str) -> NoReturn:
    """Print *message* on stderr and exit 1.

    Never returns; callers retain their declared result types.
    """
    # stderr, so ``--json``'s stdout carries nothing but a report (#582).
    err_console.print(f"[red]Error:[/red] {message}", highlight=False)
    raise typer.Exit(1)


def _build_policies(manifests: Sequence[str]) -> Tuple[List[Dict[str, Any]], str, str]:
    """Resolve the policy set: named manifests, else the decorator example manifest.

    Args:
        manifests: Manifest YAML paths from ``--manifest``. Empty means the
            example manifest.

    Returns:
        A ``(policies, source_kind, description)`` triple. ``source_kind`` is
        the coarse ``"example"`` / ``"manifest"`` label the opt-in trial
        marker records; ``description`` is for the human.

    Raises:
        typer.Exit: If a manifest is missing or invalid. Validating here rather
            than inside the runner is deliberate: this is a CLI boundary where
            a bad path is a user mistake worth failing on, whereas the runner
            is on an enforcement path where an exception can become an allow.
    """
    from kyvvu_engine import PolicyLoadError
    from kyvvu_engine import load_manifest_policies

    if not manifests:
        path = str(resources.files("kyvvu") / "manifests" / "example.yaml")
        return load_manifest_policies(path), "example", "decorator example manifest"

    try:
        policies = load_manifest_policies(list(manifests))
    except PolicyLoadError as exc:
        _fail(str(exc))
    return policies, "manifest", ", ".join(manifests)


def _enforcement_split(policies: Sequence[Dict[str, Any]]) -> Tuple[int, int]:
    """Return ``(step_execution, agent_registration)`` counts for *policies*."""
    step = sum(1 for p in policies if p.get("enforcement_point") == "step_execution")
    return step, len(policies) - step


def _warn_unresolved_paths(policies: Sequence[Dict[str, Any]], behaviors: Sequence[Any]) -> None:
    """Report paths that read as absent on every trial step, without failing it.

    A typo hint for the user's own manifest (#619), so the caller runs it
    only when the user supplied the policies with ``--manifest``. The paths
    are the policies' paths, and the example manifest's are Kyvvu's own: a
    path it reads that the steps do not carry (``properties.target.trust``
    on most paths) is absent because that step does not need it, not
    misspelled by the user. Warning about it under ``--steps`` alone named
    nothing the user wrote (#801).
    """
    engine = PolicyEngine()
    engine.load_policies(list(policies))
    for item in engine.unresolved_paths(list(behaviors)):
        err_console.print(
            f"[yellow]Warning:[/yellow] policy {item.policy_name!r} path {item.path!r} "
            "resolved on none of the trial steps.",
            highlight=False,
        )


def _render_header(
    description: str,
    status: Any,
    policies: Sequence[Dict[str, Any]],
    scenario: _Scenario,
    environment: str,
) -> None:
    """Print the policy source, the load state, the environment and the agent."""
    step_count, registration_count = _enforcement_split(policies)
    console.print()
    console.print(
        "[bold]kyvvu try[/bold] — enforcement with no account, "
        "no API key and no network"
    )
    console.print()
    console.print(f"  Policy source   {description}", highlight=False)
    console.print(
        f"  Policies        {status.policies_offered} offered, "
        f"{status.policy_count} enforcing "
        f"(state={status.load_state.value})",
        highlight=False,
    )
    console.print(
        f"                  {step_count} evaluated per step, "
        f"{registration_count} at agent registration",
        highlight=False,
    )
    console.print(
        f"  Agent           {scenario.agent_id}   risk={scenario.risk_classification}   "
        f"tools: {', '.join(scenario.allowed_tools) or '(none)'}",
        highlight=False,
        soft_wrap=True,
    )
    # The hint only makes sense when the run is NOT already development; it
    # used to read "development (KV_ENVIRONMENT=development to evaluate as
    # development)". ``soft_wrap`` leaves wrapping to the terminal: Rich's own
    # wrap at 80 columns cut the line mid-hint with no indent.
    hint = (
        ""
        if environment == "development"
        else "   (set KV_ENVIRONMENT=development to change)"
    )
    console.print(f"  Environment     {environment}{hint}", highlight=False, soft_wrap=True)
    console.print(f"  Path            {scenario.origin}", highlight=False)
    console.print()


def _render_table(decisions: Sequence[_Decision]) -> None:
    """Print one row per evaluated step."""
    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    table.add_column("#", justify="right")
    table.add_column("DECISION")
    table.add_column("RISK", justify="right")
    table.add_column("BEHAVIOUR")
    table.add_column("VIOLATED POLICY")

    for index, decision in enumerate(decisions, start=1):
        behaviour = decision.kind + (f" {decision.verb}" if decision.verb else "")
        violated = (
            "; ".join(
                f"{name} ({severity}, {severity_effect(severity).value})"
                for name, severity in decision.violated
            ) or "—"
        )
        table.add_row(
            str(index),
            Text(decision.action.upper(), style=_DECISION_STYLES.get(decision.action, "")),
            f"{decision.risk_score:.2f}",
            Text(f"{behaviour} {decision.step_name}"),
            Text(violated),
        )
    console.print(table)
    console.print()


def _evaluated_value(details: Dict[str, Any]) -> str | None:
    """Summarise the first simple rule's compared input for the verdict line."""
    for detail in details.values():
        if not isinstance(detail, dict):
            continue
        if "field" in detail and "value" in detail:
            label = str(detail["field"])
            value = detail["value"]
        elif "host" in detail:
            label = "host"
            value = detail["host"]
        elif "kind" in detail:
            label = "step type"
            value = detail["kind"]
        else:
            continue
        rendered = json_module.dumps(value, default=str, ensure_ascii=False)
        if len(rendered) > 80:
            rendered = rendered[:77] + "..."
        return f"{label} = {rendered}"
    return None


def _render_verdict(decisions: Sequence[_Decision]) -> None:
    """Print the headline outcome and what it means."""
    blocked = [d for d in decisions if d.action == "block"]
    if blocked:
        first = blocked[0]
        verdict = Text(
            f"BLOCKED — {first.step_name} was stopped before it ran "
            f"(risk {first.risk_score:.2f})"
        )
        verdict.stylize("bold red", 0, 7)
        evaluated = _evaluated_value(first.details)
        if evaluated is not None:
            verdict.append(f" — {evaluated}")
        console.print(verdict, highlight=False)
        for name, severity in first.violated:
            console.print(f"    {name} ({severity})", highlight=False)
            detail = first.details.get(name)
            if detail:
                console.print(
                    "      " + json_module.dumps(detail, default=str, ensure_ascii=False),
                    highlight=False,
                    soft_wrap=True,
                )
        console.print()
        return

    warned = [d for d in decisions if d.action == "warn"]
    if warned:
        console.print(
            "[yellow]No step was blocked[/yellow] — this path only triggered warnings.",
            highlight=False,
        )
    else:
        console.print(
            "[green]Every step was allowed[/green] — this path violates none of "
            "the loaded policies.",
            highlight=False,
        )
    console.print()


def _render_gate_epilogue(
    runner: Any,
    context: Any,
    scenario: _Scenario,
    decisions: Sequence[_Decision],
) -> Optional[_Decision]:
    """Re-evaluate the first blocked step after recording an approval gate.

    This is the part that shows what makes the engine different from a
    denylist: the block is a property of the *path*, not of the step. Nothing
    here is asserted — the gate is really recorded and the step is really
    re-evaluated, so if the verdict does not change, that is what gets printed.

    Returns:
        The re-evaluated decision, or ``None`` when no step was blocked.
    """
    from kyvvu_engine import ActionKind, Behavior

    index = next((i for i, d in enumerate(decisions) if d.action == "block"), None)
    if index is None:
        return None
    blocked = decisions[index]

    # Indexed rather than matched on ``step_name``: a path may legitimately
    # call the same tool twice, and re-running the *first* occurrence would
    # replay a different point on the path than the one that blocked.
    original = scenario.steps[index]
    gate = Behavior(
        agent_id=scenario.agent_id,
        task_id=scenario.task_id,
        action_id=uuid4().hex,
        kind=ActionKind.step_gate,
        step_name="human_approval",
        properties=_GATE_PROPERTIES,
        output=_GATE_OUTPUT,
    )
    runner.record(gate)
    after = _evaluate(runner, _make_behavior(scenario, original), context)

    console.print("[bold]The same step, after an approval gate[/bold]")
    # Derived, never hardcoded. The gate's decision is the whole mechanism, so a
    # line that describes it from a literal can go on claiming ``"pass"`` while
    # the gate carries something that clears nothing — printing a contradiction
    # directly above "is now BLOCK".
    console.print(
        f"    recorded  step.gate human_approval  "
        f"output.decision = {json_module.dumps(_GATE_DECISION)}",
        highlight=False,
    )
    console.print(
        f"    {blocked.step_name} is now "
        f"[{_DECISION_STYLES.get(after.action, 'bold')}]{after.action.upper()}[/] "
        f"(risk {after.risk_score:.2f})",
        highlight=False,
    )
    if after.action == "allow":
        console.print(
            "    Same step, same policies, different path.",
            highlight=False,
        )
        console.print(
            '    A gate only counts when it carries a result.',
            highlight=False,
        )
    else:
        # The verdict did not change, so "different path" would be false, and
        # "a gate only counts when it carries a result" would blame a gate that
        # did carry one. Name what still fires instead, from the replayed
        # verdict and not from the original one.
        console.print(
            f"    The gate did not change the verdict: {blocked.step_name} is "
            f"still {after.action.upper()}.",
            highlight=False,
        )
        names = [name for name, _severity in after.violated]
        if names:
            many = len(names) > 1
            blocking = after.action == "block"
            if many:
                subject, what = f"Policies {', '.join(names)}", "block" if blocking else "warn on"
            else:
                subject, what = f"Policy {names[0]}", "blocks" if blocking else "warns on"
            console.print(
                f"    {subject} {what} it, and an approval gate is not one of "
                f"{'their' if many else 'its'} clearing conditions.",
                highlight=False,
            )
    console.print()
    return after


def _render_next_steps(source_kind: str) -> None:
    """Print what to do next, offline first and signup last."""
    console.print("[bold]Next[/bold]")
    if source_kind == "example":
        console.print(
            "    kyvvu try --manifest path/to/manifest.yaml   "
            "enforce a manifest of your own",
            highlight=False,
        )
    console.print(
        "    kyvvu try --steps path/to/steps.yaml         "
        "run your own behaviour path",
        highlight=False,
    )
    console.print(
        "    kyvvu-serve --policy-file <manifest.yaml>    "
        'same policies over HTTP (kyvvu-engine[serve])',
        highlight=False,
        markup=False,
    )
    console.print(
        "    kyvvu init                                   "
        "scaffold an agent that runs with no account",
        highlight=False,
    )
    console.print()


def try_command(
    manifest: Optional[List[str]] = None,
    steps: Optional[str] = None,
    as_json: bool = False,
    record_trial: bool = False,
    forget_trial: bool = False,
    quiet: bool = False,
) -> None:
    """Run a behaviour path against a local policy set and show the decisions.

    Args:
        manifest: Manifest YAML paths to enforce. Empty uses the example
            manifest bundled in the ``kyvvu`` package.
        steps: Path to a YAML behaviour path. Omitted uses the bundled demo.
        as_json: Emit one JSON object instead of the rendered report.
        record_trial: Opt in to a local trial marker (#445). Off by default;
            nothing is written and nothing is sent unless this is passed.
        forget_trial: Delete any existing trial marker and exit.
        quiet: Suppress optional diagnostics, retaining errors and report data.
    """
    if forget_trial:
        path = trial_marker.marker_path()
        outcome = trial_marker.forget_marker()
        if outcome is trial_marker.ForgetResult.deleted:
            console.print(f"Deleted the local trial marker at {path}.", highlight=False)
        elif outcome is trial_marker.ForgetResult.absent:
            console.print("There was no local trial marker to delete.", highlight=False)
        else:
            # Never "there was nothing to delete": for a privacy affordance,
            # reporting data as gone while it is still on disk is the worst
            # available outcome.
            err_console.print(
                f"[red]Could not delete the local trial marker[/red] at {path}. "
                f"It is still there — check the file's permissions.",
                highlight=False,
            )
            raise typer.Exit(1)
        return

    from kyvvu_engine import KyvvuRunner
    from kyvvu_engine import PolicyLoadError
    from kyvvu_engine import EvalContext

    policies, source_kind, description = _build_policies(manifest or [])
    placeholder_notices = placeholder_warnings(
        (str(policy["name"]), policy.get("params")) for policy in policies
    )
    scenario = _load_scenario(steps) if steps else _demo_scenario()

    # EVERY setting that could redirect this run is pinned here rather than
    # read from the environment. The claim is not just "no network" but "these
    # policies": a demo that silently enforced something else because the shell
    # exported a variable would be worse than one that refused to run.
    #
    # ``policy_file=""`` is the one that bites hardest, and it is this PR that
    # introduces ``KV_POLICY_FILE`` as a first-class deployment setting. Left
    # unpinned, an exported typo made ``kyvvu try`` print a header naming the
    # example manifest, load zero policies, allow all four steps — and, with
    # ``--manifest``, exit 0 with ``"blocked": false``, so the ``--json`` CI
    # smoke test the docs recommend passed green while enforcing nothing.
    # Resolved exactly as ``Kyvvu(...)`` and a bare ``KyvvuSettings()`` resolve
    # it (#567): ``KV_ENVIRONMENT``, else ``production``. It is printed, so a
    # policy that applies only to one environment is never a silent surprise.
    environment = KyvvuSettings().environment
    runner = KyvvuRunner(
        policies=policies,
        policy_file="",
        api_url="",
        api_key=None,
        agent_key=None,
        policy_cache_path="",
        log_location="none",
        incident_location="none",
        sweep_enabled=False,
        environment=environment,
    )
    # Loads through the runner's own dispatch and announces an empty set on
    # stderr through the #441 signal, rather than this command deciding for
    # itself what counts as a loud enough warning. A set containing a policy
    # that cannot be loaded raises (#582) instead of loading partly; the one
    # way to reach that here is a problem that only shows across manifests,
    # such as the same policy name in two of them.
    try:
        status = runner.ensure_policies()
    except PolicyLoadError as exc:
        _fail(str(exc))

    context = EvalContext(
        agent_id=scenario.agent_id,
        task_id=scenario.task_id,
        environment=environment,
        risk_classification=scenario.risk_classification,
        agent_allowed_tools=scenario.allowed_tools,
    )

    behaviors = [_make_behavior(scenario, step) for step in scenario.steps]
    _open_trial_task(runner, scenario, context)
    decisions = [_evaluate(runner, behavior, context) for behavior in behaviors]
    if manifest and not quiet:
        _warn_unresolved_paths(policies, behaviors)
    counts = {
        action: sum(1 for d in decisions if d.action == action)
        for action in ("allow", "warn", "block")
    }
    blocked = counts["block"] > 0

    if as_json:
        payload = offline_decision_report(
            decisions, status, scenario, source_kind=source_kind, description=description,
            environment=environment, notices=placeholder_notices,
        )
        typer.echo(json_module.dumps(payload, indent=2, default=str))
    else:
        _render_header(description, status, policies, scenario, environment)
        for notice in ([] if quiet else placeholder_notices):
            console.print(f"[yellow]Warning:[/yellow] {notice}", highlight=False)
        _render_table(decisions)
        _render_verdict(decisions)
        _render_gate_epilogue(runner, context, scenario, decisions)
        _render_next_steps(source_kind)

    if record_trial:
        recorded = trial_marker.record_run(
            policy_source=source_kind, decisions=counts, blocked=blocked
        )
        if recorded is None and not quiet:
            # The report the user asked for has already been printed. An
            # optional breadcrumb must not retroactively fail it, so this is a
            # note on stderr and not an exit code.
            err_console.print(
                f"Could not write the local trial marker at "
                f"{trial_marker.marker_path()} — continuing; nothing else "
                f"depends on it.",
                highlight=False,
            )
        elif recorded is not None and not as_json:
            console.print(
                f"Recorded a local trial marker at {recorded} (delete it with "
                "kyvvu try --forget-trial).",
                highlight=False,
            )
    elif not as_json:
        console.print(trial_marker.OPT_IN_HINT, highlight=False)

    _exit_on_a_run_that_enforced_nothing(status)


def _exit_on_a_run_that_enforced_nothing(status: Any) -> None:
    """Exit non-zero, with a reason, when the run did not really enforce.

    ``kyvvu try --json`` is recommended in the docs as a CI smoke test, so its
    exit code has to mean something. A manifest that is valid but empty
    produces an ``allow`` for every step and ``"blocked": false``, a green check
    for an ungoverned agent, so it exits 1.

    There is no partial case to gate any more (#582): a policy that cannot be
    loaded raises ``PolicyLoadError`` out of the load, which ``try_command``
    turns into exit 1 before any verdict is printed, so a run that gets this
    far enforced every policy it was given. That is also why the old check that
    the example manifest loaded in full is gone: it cannot load in part.

    The #441 stderr signal has already explained *which* state it is; this adds
    the CLI's own line, because an exit code with no message is the accidental
    kind. Written to stderr so ``--json``'s stdout stays parseable.

    Args:
        status: The runner's :class:`~kyvvu_engine.schemas.PolicyStatus`.

    Raises:
        typer.Exit: With status 1, when nothing was enforced.
    """
    if status.policy_count == 0:
        err_console.print(
            f"[red]Nothing was enforced[/red] — 0 policies are in effect "
            f"(state={status.load_state.value}), so every step above was "
            f"allowed by default rather than by decision. Exiting 1: a run "
            f"that enforces nothing must not report success.",
            highlight=False,
        )
        raise typer.Exit(1)
