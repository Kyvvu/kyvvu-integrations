"""Replay past Claude Code sessions through the mapper and engine.

``kyvvu-claude report`` reads the transcripts Claude Code keeps under
``~/.claude/projects`` and, for each, replays every tool call through the same
mapper and engine the live hooks use, then reports what the configured manifest
would flag. It fetches nothing, uploads nothing and changes nothing: the
replayed sessions never leave the machine.

This module owns the whole replay. :func:`run` discovers transcripts, resolves
the policy set, replays each session and returns structured results; the CLI
``report`` command parses options, calls :func:`run`, and prints. Every tool
call is turned into a decision by :mod:`kyvvu_claude.evaluation`, the same
boundary the hooks use, so a flagged step here is one a live session would have
denied or asked about.

A session is replayed against **its own** project root — the ``cwd`` recorded
in its transcript — and always classified as if enforcing, so the report states
what the manifest would do even when the installed config only monitors. A
session's sub-agent transcripts are replayed inside it, as the live hook
evaluates them in the parent's task.
"""

from __future__ import annotations

import contextlib
import dataclasses
import heapq
import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import typer
from rich.console import Console

from kyvvu_claude import exit_codes
from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation
from kyvvu_claude import policy_cache
from kyvvu_claude.agent import declared_tools
from kyvvu_claude.mapper import make_task_behavior, map_tool_to_behavior
from kyvvu_claude.transcript import iter_tool_uses

console = Console()


def _claude_projects_dir() -> Path:
    """Where Claude Code keeps its per-project session transcripts.

    Resolved at call time rather than import time so a test (and a shell that
    sets ``HOME``) is honoured, and so the report scans the right home.
    """
    return Path.home() / ".claude" / "projects"


#: ``--since`` grammar: an integer with a unit suffix (``30d``, ``12h``, ``90m``,
#: ``45s`` or ``2w``). A bare integer means days.
_SINCE_PATTERN = re.compile(r"^\s*(\d+)\s*([smhdw]?)\s*$", re.IGNORECASE)
_SINCE_UNITS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
    "": 86400,  # a bare number is days
}


def _parse_since(since: str) -> timedelta:
    """Parse a ``--since`` window such as ``30d`` into a :class:`timedelta`.

    Args:
        since: The window, an integer with an optional ``s``/``m``/``h``/``d``/
            ``w`` suffix; a bare integer is days.

    Returns:
        The window as a :class:`timedelta`.

    Raises:
        typer.BadParameter: If *since* is not in the grammar.
    """
    match = _SINCE_PATTERN.match(since or "")
    if match is None:
        raise typer.BadParameter(
            f"--since must be a number with an optional s/m/h/d/w suffix, not {since!r}"
        )
    value, unit = int(match.group(1)), match.group(2).lower()
    return timedelta(seconds=value * _SINCE_UNITS[unit])


def _encoded_project_prefix(project: Path) -> str:
    """Claude Code's directory name for *project*.

    Claude Code stores each project's transcripts under
    ``~/.claude/projects/<encoded>`` where ``<encoded>`` is the absolute path
    with the path separators and dots replaced by ``-``. Resolving the path
    first means ``--project .`` and an absolute path name the same directory.
    """
    resolved = str(project.expanduser().resolve())
    return re.sub(r"[^A-Za-z0-9]", "-", resolved)


@dataclasses.dataclass(frozen=True)
class _Session:
    """One Claude Code session: its main transcript and its sub-agents' transcripts.

    Claude Code writes a sub-agent's calls to
    ``<session>/subagents/agent-<id>.jsonl`` beside the parent's
    ``<session>.jsonl``. The live hook evaluates them in the parent's task, so
    the replay keeps them together.
    """

    transcript: Path
    subagents: tuple[Path, ...]

    @property
    def files(self) -> tuple[Path, ...]:
        """Every transcript of the session, the main one first."""
        return (self.transcript, *self.subagents)


def _discover_transcripts(since: timedelta, project: Path | None) -> list[_Session]:
    """Find sessions with a transcript modified within *since*, newest first.

    Args:
        since: Only sessions with a transcript whose mtime is within this window
            are returned.
        project: When given, only that project's transcript directory is read.

    Returns:
        The matching sessions, most-recently-modified first.
    """
    projects_dir = _claude_projects_dir()
    if not projects_dir.is_dir():
        return []
    cutoff = (datetime.now(timezone.utc) - since).timestamp()
    if project is not None:
        roots = [projects_dir / _encoded_project_prefix(project)]
    else:
        roots = [p for p in projects_dir.iterdir() if p.is_dir()]

    found: list[tuple[float, _Session]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.glob("*.jsonl"):
            session = _Session(
                path, tuple(sorted((root / path.stem / "subagents").glob("*.jsonl")))
            )
            try:
                modified = max(f.stat().st_mtime for f in session.files)
            except OSError:
                continue
            if modified >= cutoff:
                found.append((modified, session))
    found.sort(key=lambda item: item[0], reverse=True)
    return [session for _, session in found]


def _read_cache(cfg_dir: Path | None = None) -> list[dict[str, Any]] | None:
    """Read the on-disk policy cache, reporting corruption instead of raising.

    The cache read raises on a malformed file so the enforcement path cannot
    mistake "unreadable" for "no policies". The report is a diagnostic surface,
    so here the error is printed and ``None`` returned.

    Returns:
        The cached policy list, or ``None`` when the cache is unreadable.
    """
    try:
        return policy_cache.read(cfg_dir).policies
    except ValueError as exc:
        console.print(f"[red]Policy cache is unreadable:[/red] {exc}")
        console.print(
            "[yellow]Nothing is being enforced from this cache. "
            "Run 'kyvvu-claude refresh' to rebuild it.[/yellow]"
        )
        return None


def _resolve_report_policies(
    cfg: config_mod.Config, manifest: Path | None
) -> tuple[list[dict[str, Any]], str]:
    """The policy set to replay against, and a label naming where it came from.

    ``--manifest FILE`` wins; otherwise the configured source — a local manifest
    (``policy_file``) for an unregistered agent, or the platform's on-disk policy
    cache for a registered one. Nothing is fetched: the cache is read as it is,
    exactly as the hot ``PreToolUse`` path reads it.

    Args:
        cfg: Current configuration.
        manifest: An explicit manifest file, or ``None``.

    Returns:
        ``(policies, source_label)``.

    Raises:
        typer.Exit: If no policy set can be resolved.
    """
    # A manifest is read as the live path reads it (``local_policies``), so
    # its policies keep manifest order and a tie names the policy the hook does.
    if manifest is not None:
        return evaluation.local_policies(manifest), f"manifest {manifest}"
    if cfg.effective_policy_file:
        return (
            evaluation.local_policies(cfg.effective_policy_file),
            f"local manifest {cfg.effective_policy_file}",
        )
    cached = _read_cache()
    if cached:
        return cached, "platform (cached policy set)"
    console.print(
        "[yellow]No policies to replay against. Run 'kyvvu-claude setup' (or "
        "'kyvvu-claude setup --local'), or pass --manifest FILE.[/yellow]"
    )
    raise typer.Exit(exit_codes.ERROR)


def _report_runner(cfg: config_mod.Config, policies: list[dict[str, Any]]) -> Any:
    """A runner holding *policies*, for offline replay.

    Loads the already-resolved set directly with
    :meth:`~kyvvu_engine.io.runner.KyvvuRunner.load_policies`, so the replay
    neither fetches nor writes: it evaluates against exactly the set the report
    resolved, through the same engine the hooks use.

    It reports no incidents either: the replayed steps are history, already
    decided when they ran, so the runner is built with the incident sink off
    whatever the configuration names.
    """
    from kyvvu_engine import PolicySourceKind

    runner = evaluation.build_runner(dataclasses.replace(cfg, incident_location="none"))
    runner.load_policies(policies, source=PolicySourceKind.disk_cache)
    return runner


def _session_project_root(transcript: Path) -> str:
    """The project root a session ran in, read from its transcript's ``cwd``.

    The first tool-call entry carrying a ``cwd`` names the directory the session
    ran in. A session is replayed against that root so its writes are judged
    against its own project — a write inside project A is not reported as
    "outside the project" merely because the report was run from project B.
    Falls back to the current directory when no entry records a ``cwd``.

    Args:
        transcript: The session transcript file.

    Returns:
        The absolute project root as a string.
    """
    for use in iter_tool_uses(transcript):
        cwd = use.get("cwd")
        if cwd:
            return str(cwd)
    return str(Path.cwd())


def _session_tool_uses(session: _Session) -> Iterator[dict[str, Any]]:
    """Every ``tool_use`` of *session*, its sub-agents' among the parent's.

    The transcripts are merged by entry ``timestamp``, which is how the calls
    reached the live hook. An entry with no timestamp keeps the one before it
    in its file, and a tie goes to the main transcript, then the sub-agents in
    path order.
    """

    def keyed(path: Path) -> Iterator[tuple[str, dict[str, Any]]]:
        last = ""
        for use in iter_tool_uses(path):
            last = use["timestamp"] or last
            yield last, use

    for _, use in heapq.merge(*(keyed(p) for p in session.files), key=lambda item: item[0]):
        yield use


def _replay_session(
    session: _Session,
    policies: list[dict[str, Any]],
    cfg: config_mod.Config,
) -> dict[str, Any]:
    """Replay one session through the engine and report what it would flag.

    A fresh runner per session, so taint and path state start clean and build
    exactly as they did live: a ``task.start`` opens the task, then each
    ``tool_use`` block is mapped with :func:`map_tool_to_behavior`, evaluated,
    and (when allowed) recorded so a later step sees it. The verdict for each
    step comes from :func:`kyvvu_claude.evaluation.evaluate_tool_call`, the same
    evaluation path the live ``PreToolUse`` hook uses — a replay and a live
    session therefore produce the identical decision for the identical result.

    The replay always classifies as if enforcing, so the report states what the
    manifest *would* do even when the installed config only monitors. Each
    session is evaluated against its own project root, read from the transcript.

    Args:
        session: The session's transcripts.
        policies: The resolved policy set.
        cfg: Current configuration.

    Returns:
        A dict with ``project``, ``session``, ``date``, ``tool_calls`` and
        ``flagged`` (a list of ``{decision, policy, severity, tool, detail}``).
    """
    from kyvvu_engine import Action, ActionKind, AgentBindingError, EvalContext

    from kyvvu_claude.session_handlers import _tool_summary

    agent_id = cfg.agent_id or "report-replay"
    task_id = f"report-{uuid4().hex[:16]}"
    runner = _report_runner(cfg, policies)
    ctx = EvalContext(
        agent_id=agent_id,
        environment=cfg.environment,
        risk_classification=cfg.risk_classification,
        agent_allowed_tools=declared_tools(cfg),
        project_root=_session_project_root(session.transcript),
    )

    seq = 1
    # Record (not evaluate) the task.start: recording it opens the task in the
    # runner, which every later step's evaluate() needs. This mirrors a live
    # session, whose task.start is in the runner's history before any tool call.
    evaluation.record_behavior(
        runner,
        make_task_behavior(
            kind=ActionKind.task_start, task_id=task_id, seq=seq, agent_id=agent_id,
        ),
        ctx,
    )

    flagged: list[dict[str, Any]] = []
    tool_calls = 0
    for use in _session_tool_uses(session):
        tool_calls += 1
        seq += 1
        behavior = map_tool_to_behavior(
            tool_name=use["name"],
            tool_input=use["input"],
            task_id=task_id,
            seq=seq,
            agent_id=agent_id,
            template_path=cfg.template_file.strip() or None,
        ).model_copy(update={"action_id": uuid4().hex})
        try:
            # Classify as if enforcing so the report shows what the manifest
            # would do regardless of the installed config's enforce flag.
            result, verdict = evaluation.evaluate_tool_call(
                runner, behavior, ctx, enforce=True
            )
        except AgentBindingError:
            # A set served for another agent governs nothing here; stop
            # replaying rather than mislabel every later step.
            break
        except Exception:  # noqa: BLE001, S112 — a bad step must not abort the report
            continue
        if verdict.decision in ("deny", "ask"):
            flagged.append({
                "decision": verdict.decision,
                "policy": verdict.policy_name or "unknown",
                "severity": verdict.severity or "unknown",
                "tool": use["name"],
                "detail": _tool_summary(use["name"], use["input"]),
            })
        if result.action != Action.block:
            # The engine records a blocked step itself; settle the rest so a
            # later step's path/taint rules see this one.
            with contextlib.suppress(Exception):
                evaluation.record_behavior(
                    runner, behavior.model_copy(update={"output": {"status": "replayed"}})
                )

    transcript = session.transcript
    return {
        "project": _project_label(transcript),
        "session": transcript.stem,
        "date": _transcript_date(transcript),
        "tool_calls": tool_calls,
        "flagged": flagged,
    }


def _project_label(transcript: Path) -> str:
    """A readable project name for the transcript's directory."""
    name = transcript.parent.name
    # Claude Code encodes an absolute path with '-' separators; show it back as
    # a path, best effort, without pretending to perfectly invert the encoding.
    return name.replace("-", "/") if name.startswith("-") else name


def _transcript_date(transcript: Path) -> str:
    """The transcript's modification date (YYYY-MM-DD), or ``?`` if unreadable."""
    try:
        return datetime.fromtimestamp(
            transcript.stat().st_mtime, tz=timezone.utc
        ).strftime("%Y-%m-%d")
    except OSError:
        return "?"


def run(
    cfg: config_mod.Config,
    *,
    since: str,
    project: Path | None,
    manifest: Path | None,
) -> dict[str, Any]:
    """Discover, resolve and replay, returning the full report as data.

    Args:
        cfg: Current configuration.
        since: The ``--since`` window.
        project: An optional project directory to limit discovery to.
        manifest: An optional manifest file to replay against.

    Returns:
        A dict with ``since``, ``policy_source``, ``sessions`` and ``totals``.

    Raises:
        typer.BadParameter: If *since* is not in the grammar.
        typer.Exit: If no policy set can be resolved.
    """
    window = _parse_since(since)
    policies, source_label = _resolve_report_policies(cfg, manifest)
    sessions = [
        _replay_session(s, policies, cfg) for s in _discover_transcripts(window, project)
    ]
    total_calls = sum(s["tool_calls"] for s in sessions)
    total_denied = sum(
        1 for s in sessions for f in s["flagged"] if f["decision"] == "deny"
    )
    total_asked = sum(
        1 for s in sessions for f in s["flagged"] if f["decision"] == "ask"
    )
    return {
        "since": since,
        "policy_source": source_label,
        "sessions": sessions,
        "totals": {
            "sessions": len(sessions),
            "tool_calls": total_calls,
            "denied": total_denied,
            "asked": total_asked,
        },
    }
