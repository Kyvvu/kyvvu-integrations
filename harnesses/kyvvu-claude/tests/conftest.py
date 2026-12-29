"""Shared test fixtures for kyvvu-claude tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu_claude import session_log

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))


@pytest.fixture()
def socket_dir() -> Iterator[Path]:
    """A private directory per test for Unix sockets: ``tmp_path`` can be too deep for the AF_UNIX path limit."""
    with tempfile.TemporaryDirectory(prefix="kvs-", dir="/tmp") as directory:  # noqa: S108 - short on every platform
        yield Path(directory)


@pytest.fixture(autouse=True)
def _isolate_host_settings(tmp_path: Path, socket_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Host-hook inspection must not depend on the developer's hook config."""
    # Nested native suites still need the exact engine source in uv's cache.
    monkeypatch.setenv("UV_CACHE_DIR", os.environ.get("UV_CACHE_DIR", str(Path.home() / ".cache/uv")))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(socket_dir))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


@pytest.fixture(autouse=True)
def _no_browser() -> Iterator[None]:
    """Never open a real browser tab during tests.

    ``kyvvu claude setup`` opens the Workspace -> API Keys page for a human.
    A test exercising that path must not spawn tabs on the developer's machine,
    so ``webbrowser.open`` is neutralised for every test as a safety net (the
    command itself also guards on an interactive TTY).
    """
    with patch("webbrowser.open", return_value=True):
        yield


@pytest.fixture(autouse=True)
def _no_sidecar_service() -> Iterator[None]:
    """Never touch a real per-user service during tests.

    ``kyvvu claude setup`` removes the retired per-user launchd/systemd
    service. A test must not call ``launchctl`` or delete files under the
    developer's real home, so the removal step is neutralised; a dedicated
    test restores the real wiring with the service layer's ``_run`` recorded
    to assert the removal is actually performed.
    """
    with patch("kyvvu_claude.cli._ensure_sidecar_running", return_value=None):
        yield


@pytest.fixture(autouse=True)
def _no_network_policy_fetch(request: pytest.FixtureRequest) -> Iterator[None]:
    """Stop hook tests from making live policy-fetch HTTP calls.

    Hook handlers fetch policies through ``KyvvuRunner.fetch_policies()``.
    Here we no-op that call so the on-disk ``policy_cache.json`` written by a
    test stays the single source of truth — the runner falls back to the disk
    cache when no policies are fetched. The real ``PolicyEngine`` still runs,
    so enforcement behavior is exercised end to end.

    A test marked ``real_policy_fetch`` opts out and gets the genuine fetch,
    so it can point the configuration at a local platform and see what a
    session really loads. Stubbing the fetch everywhere is what hid a
    SessionStart that never fetched at all.
    """
    if request.node.get_closest_marker("real_policy_fetch") is not None:
        yield
        return
    try:
        from kyvvu_engine.io.runner import KyvvuRunner
    except Exception:
        yield
        return
    with patch.object(KyvvuRunner, "fetch_policies", return_value=None):
        yield


@pytest.fixture(autouse=True)
def _no_ambient_init_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's shell out of ``kyvvu-claude init``.

    ``init`` takes ``--api-url`` and ``--api-key`` from ``KV_API_URL`` and
    ``KV_API_KEY`` and then skips their prompts, so a shell that exports
    either would shift every piped answer in the init tests by one line.
    """
    monkeypatch.delenv("KV_API_URL", raising=False)
    monkeypatch.delenv("KV_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _fresh_policy_signal_ledger() -> Iterator[None]:
    """Model what a hook actually is: a brand-new process every time.

    The engine's non-enforcement signal is deduplicated per *process* by an
    outcome signature, which is right for a long-lived decorator integration agent and
    wrong for this package — every hook invocation is its own subprocess, so a
    real session announces on each one. Left alone, the first test to reach an
    ungoverned state silences every later test that reaches the same one, and
    the order-dependence shows up as a test that passes alone and fails in the
    suite.
    """
    try:
        from kyvvu_engine.io.runner import _reset_policy_signals
    except Exception:
        yield
        return
    _reset_policy_signals()
    yield
    _reset_policy_signals()


@pytest.fixture(autouse=True)
def _reset_template_cache() -> Iterator[None]:
    """Keep the per-path behavior template cache from leaking between tests.

    The mapper caches each template by path and reads it once, so a test that
    loads a custom template would otherwise pin it for every later test in the
    worker. Clear the cache before and after each test so each starts from a
    cold cache.
    """
    from kyvvu_claude import mapper

    mapper._TEMPLATE_CACHE.clear()
    yield
    mapper._TEMPLATE_CACHE.clear()


@pytest.fixture(autouse=True)
def _isolate_session_log(tmp_path: Path) -> Iterator[None]:
    """Keep the suite out of the developer's real ``~/.kyvvu-claude/session.log``.

    Every ``session_log`` writer falls back to the module-level ``LOG_FILE``
    when a handler is called without an explicit ``log_file``, which most tests
    do. Left alone, running the suite appends test fixtures -- ALLOWED/BLOCKED
    lines for ``/etc/passwd`` and the like -- to the real log and rotates it,
    destroying whatever was there.
    """
    log_file = tmp_path / "session.log"
    with patch.object(session_log, "LOG_FILE", log_file), \
         patch.object(session_log, "LOG_BACKUP", tmp_path / "session.log.1"):
        yield


@pytest.fixture(autouse=True)
def _isolate_legacy_state_dir(tmp_path: Path) -> Iterator[None]:
    """Keep every in-process ``kyvvu claude`` command away from the real ``~/.kyvvu-claude``.

    Each command first moves that directory's contents into ``CONFIG_DIR``,
    which a test usually points at its own temporary directory -- so left
    alone, a CLI test would carry the developer's real state off into it.
    """
    with patch("kyvvu_claude.config.LEGACY_CONFIG_DIR", tmp_path / "no-legacy-state"):
        yield


@pytest.fixture(autouse=True)
def _reap_spawned_serves() -> Iterator[None]:
    """End every real ``kyvvu-serve`` a test spawned, whatever the test did.

    A test that runs SessionStart without a SessionEnd leaves the session's
    serve alive until its one-hour ``--idle-exit``. Record each pid the spawn
    returns and terminate it at teardown.
    """
    import os
    import signal

    from kyvvu_claude import serve_process

    real_spawn = serve_process._spawn
    identities: list[dict[str, Any]] = []

    def _recording_spawn(*args: Any, **kwargs: Any) -> int:
        pid = real_spawn(*args, **kwargs)
        identity = serve_process.lifecycle.process_identity(pid)
        if identity is not None:
            identities.append(identity)
        return pid

    with patch.object(serve_process, "_spawn", _recording_spawn):
        yield
    for identity in identities:
        try:
            if serve_process.lifecycle.matches(identity):
                os.kill(identity["pid"], signal.SIGKILL)
        except OSError:
            pass


@pytest.fixture()
def tmp_config_dir(tmp_path: Path) -> Path:
    """Return a temporary directory to use as ~/.kyvvu-claude/."""
    config_dir = tmp_path / ".kyvvu-claude"
    config_dir.mkdir()
    return config_dir


@pytest.fixture()
def sample_config_data() -> dict[str, Any]:
    """Return a complete sample config dict."""
    return {
        "api_url": "http://localhost:8000",
        "log_location": "",
        "log_format": "kv",
        "api_key": "KvKey-test-key-12345",  # gitleaks:allow - synthetic fixture, never a credential
        "agent_id": "agent-abc-123",
        "agent_key": "claude-code-testhost-testuser",
        "enforce": False,
        "environment": "development",
        "risk_classification": "limited",
        "session_idle_timeout_seconds": 300,
        "log_full_content": False,
    }


@pytest.fixture()
def sample_policies() -> list[dict[str, Any]]:
    """Return a minimal list of policy dicts for testing."""
    return [
        {
            "id": 1,
            "name": "no-env-writes",
            "enforcement_point": "step_execution",
            "rule_type": "field_matches_regex",
            "params": {"field": "properties.target.host", "pattern": r".*\.env.*"},
            "severity": "critical",
            "enabled": True,
        },
    ]


@pytest.fixture()
def write_policy_cache(tmp_config_dir: Path) -> Any:
    """Factory fixture: writes a policy cache file and returns the path."""

    def _write(policies: list[dict[str, Any]]) -> Path:
        cache_path = tmp_config_dir / "policy_cache.json"
        cache_path.write_text(
            json.dumps(
                {
                    "fetched_at": "2026-06-08T14:30:00Z",
                    "etag": '"test-etag"',
                    "api_url": "http://localhost:8000",
                    "policies": policies,
                }
            )
        )
        return cache_path

    return _write


class ScriptedServe:
    """The session's ``kyvvu-serve``, scripted: records what the hooks ask of it.

    The answers are the serve's own: ``/evaluate`` allows, ``/record`` takes
    the step, ``/end_task`` takes the close. The point under test is the hook
    side -- that the calls reach the serve and that the hook persists no
    history of its own. A test that needs a refusal scripts it by replacing
    :meth:`evaluate` or :meth:`record`.
    """

    def __init__(self) -> None:
        self.evaluated: list[dict[str, Any]] = []
        self.recorded: list[dict[str, Any]] = []
        self.ended_tasks: list[str] = []
        # The task boundary records, per task, in record order. The real
        # serve's ``end_task`` exports the task's buffered steps -- the
        # boundary among them -- so a test reads the close the platform
        # retains from here rather than from the hook side.
        self.recorded_boundaries: dict[str, list[dict[str, Any]]] = {}
        self._seen_action_ids: set[str] = set()
        self._seq_counter: int = 0
        # The verdict /evaluate returns. A test that exercises a deny, a warn
        # or a refusal sets this (or replaces :meth:`evaluate`): the hook side
        # under test maps it to the Claude Code decision.
        self.action = "allow"
        self.risk_score = 0.0
        self.policy_name = ""
        self.policy_severity = ""
        # ``(PolicyEngine, EvalContext)`` against the session's cached
        # policies, set by the fixture's cache-aware hook; ``None`` when the
        # session is ungoverned, in which case an unscripted verdict allows.
        self.engine: Any = None

    def health(self, *, timeout: float = 5.0) -> Any:
        from kyvvu_engine import PolicyLoadState, PolicyStatus

        return PolicyStatus(
            load_state=PolicyLoadState.enforcing if self.engine is not None else PolicyLoadState.none_configured,
            policy_count=self.engine[0].policy_count() if self.engine is not None else 0,
            source="local",
        )

    def evaluate(self, behavior: Any, context: Any, *, timeout: float = 10.0) -> Any:
        from kyvvu_claude.serve_client import EvaluateResult

        dumped = behavior.model_dump(mode="json") if hasattr(behavior, "model_dump") else dict(behavior)
        self.evaluated.append(dumped)
        action = self.action
        policy_name = self.policy_name
        severity = self.policy_severity
        if not policy_name and self.engine is not None:
            # No specific verdict scripted: judge the call against the
            # session's cached policies, so behavior tests read the verdict
            # the real serve would give rather than an unconditional allow.
            judged = self._judge(dumped, context)
            if judged is not None:
                action, policy_name, severity = judged
        blocked = action == "block"
        if policy_name:
            from kyvvu_engine.schemas import PolicyResult

            policies = (
                PolicyResult(
                    policy_id=1,
                    name=policy_name,
                    severity=severity,
                    violated=True,
                ),
            )
        else:
            policies = ()
        return EvaluateResult(
            action=action,
            risk_score=self.risk_score,
            policies=policies,
            action_id=dumped.get("action_id"),
            blocked=blocked,
            recorded_seq=None,
        )

    def _judge(self, dumped: dict[str, Any], context: Any = None) -> tuple[str, str, str] | None:
        """Evaluate one step against the scripted engine's cached policies.

        The call's own ``EvalContext`` (carrying ``project_root`` for the
        containment rules) is used when given; the fixture's falls back.
        Returns ``(action, policy_name, severity)`` of the worst violated
        policy, or ``None`` when nothing fails.
        """
        from kyvvu_engine.schemas import Behavior, EvalContext

        engine, fallback_context = self.engine
        if context is None:
            context = fallback_context
        elif not isinstance(context, EvalContext):
            try:
                context = EvalContext.model_validate(context)
            except Exception:
                context = fallback_context
        try:
            behavior = Behavior(**{k: v for k, v in dumped.items() if k != "output"})
            result = engine.evaluate(behavior, context)
        except Exception:
            return None
        violated = [pr for pr in result.policies if pr.violated]
        if not violated:
            return None
        worst = max(
            violated,
            key=lambda pr: {"low": 0, "medium": 1, "high": 2, "critical": 3}.get(pr.severity, 1),
        )
        action = result.action.value if hasattr(result.action, "value") else str(result.action)
        return action, worst.name, worst.severity

    def record(self, step: Any, context: Any = None, *, timeout: float = 10.0) -> Any:
        from kyvvu_claude.serve_client import RecordResult

        dumped = step.model_dump(mode="json") if hasattr(step, "model_dump") else dict(step)
        # A serve takes each action_id once: a re-record of an id already
        # taken (a transcript line re-read after a cursor slip) is the 422 the
        # hook treats as already-recorded, not a duplicate.
        aid = dumped.get("action_id")
        if aid and aid in self._seen_action_ids:
            from kyvvu_claude.serve_client import ServeRejected

            raise ServeRejected(422, f"action_id {aid} is already recorded")
        if aid:
            self._seen_action_ids.add(aid)
        # The serve assigns the seq as it settles the step.
        self._seq_counter += 1
        dumped["seq"] = self._seq_counter
        self.recorded.append(dumped)
        kind = dumped.get("kind")
        if kind in ("task.start", "task.end", "task.error"):
            self.recorded_boundaries.setdefault(dumped.get("task_id", ""), []).append(dumped)
        # Settle the step into the scripted engine so a path rule (a secret
        # read tainting a later network call) sees it on the next evaluation.
        if self.engine is not None:
            from kyvvu_engine.schemas import Behavior

            engine, _ = self.engine
            try:
                engine.record(Behavior(**dumped))
            except Exception:  # noqa: S110 — a step the engine rejects is not settled
                pass
        return RecordResult(seq=len(self.recorded), task_id=dumped.get("task_id", ""))

    def end_task(self, task_id: str, agent_id: str, *, timeout: float = 5.0) -> None:
        self.ended_tasks.append(task_id)
        # The real serve's ``end_task`` settles the task's record and exports
        # it: after it, the task's writes are closed. A boundary the hook
        # never recorded is not in the export, which is what the boundary
        # assertions read.
        self.recorded_boundaries.setdefault(task_id, [])


@pytest.fixture()
def scripted_serve(tmp_config_dir: Path) -> Iterator[tuple[Path, "ScriptedServe"]]:
    """An install whose sessions route through a scripted serve.

    Every session's tool hooks take the serve path (the routing gate's token
    marker is written per session id on demand); the serve is the test
    double, so no process is spawned and the hook side is what runs. Yields
    ``(config_dir, serve)``.
    """
    import hashlib

    from kyvvu_claude import session_handlers as hooks, serve_hooks
    from kyvvu_claude import session as session_mod

    serve = ScriptedServe()

    def _refresh_engine() -> None:
        """Point the scripted serve's engine at the session's cached policies.

        Read fresh on every hook (the fixture's ``_client`` calls it), so a
        test that rewrites the policy cache mid-test sees the new set, and a
        missing or ungoverned cache leaves the serve judging nothing.
        """
        from kyvvu_engine import PolicyEngine
        from kyvvu_engine.schemas import EvalContext

        from kyvvu_claude import policy_cache

        try:
            envelope = policy_cache.read(tmp_config_dir)
            policies = list(getattr(envelope, "policies", []) or [])
        except Exception:
            policies = []
        if not policies:
            serve.engine = None
            return
        engine = PolicyEngine()
        engine.load_policies(policies)
        context = EvalContext(
            agent_id="agent-test-id",
            environment="development",
            risk_classification="limited",
        )
        serve.engine = (engine, context)

    def _mark(session_id: str, root: Path) -> None:
        # The serve-routed routing gate keys on the session's token marker,
        # which a serve-routed SessionStart leaves behind. Model that marker
        # eagerly for any session id a test uses, so a hook routes at the
        # scripted serve whether or not the test ran SessionStart first.
        serve_dir = root / "serve"
        serve_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
        (serve_dir / f"{digest}.t").write_text("test-token", encoding="utf-8")
        (serve_dir / f"{digest}.s").write_text("", encoding="utf-8")

    def _client(session_id: str, cfg: Any, config_dir: Any = None) -> "ScriptedServe":
        root = Path(config_dir) if config_dir is not None else tmp_config_dir
        _mark(session_id, root)
        _refresh_engine()
        if session_mod.load_session(session_id, root) is None:
            session_mod.create_session(session_id, config_dir=root)
        return serve

    for session_id in (
        "s1", "s2", "s-inc", "s-incfail", "s-noninc", "s-mon", "s-warn",
        "s-trans", "s-nodup", "s-notrans", "s-order", "s-clear", "s-res",
        "dispatch-test", "new-session", "blocked-gate-retry",
    ):
        _mark(session_id, tmp_config_dir)

    def _stop(session_id: str, config_dir: Any, *, task_id: Any = None, agent_id: Any = None, **_: Any) -> None:
        # Both the SessionEnd and the /clear rotation end a task through
        # ``serve_process.stop`` (which issues the engine's ``end_task`` then
        # reaps the process). The scripted serve never spawned a process, so
        # only the end is modelled here.
        if task_id:
            serve.ended_tasks.append(task_id)

    with (
        patch.object(serve_hooks, "_session_client", _client),
        patch.object(hooks.serve_process, "stop", _stop),
        patch.object(
            hooks,
            "_start_session_serve",
            lambda session_id, cfg, config_dir=None: _client(session_id, cfg, config_dir),
        ),
    ):
        yield tmp_config_dir, serve


@pytest.fixture()
def bind_scripted_serve(tmp_config_dir: Path) -> Any:
    """Factory: route a test's hooks through the scripted serve.

    Returns a callable the test (or a fixture) invokes once to install the
    routing. Splitting the install from the fixture lets a class decide to
    opt in without forcing every test of the module through the serve.
    """
    from contextlib import ExitStack

    installs: list[ExitStack] = []

    def _install() -> "ScriptedServe":
        stack = ExitStack()
        serve = _install_scripted_serve(tmp_config_dir, stack)
        installs.append(stack)
        return serve

    yield _install
    for stack in installs:
        stack.close()


def _install_scripted_serve(config_dir: Path, stack: Any) -> "ScriptedServe":
    """Install the scripted-serve routing for *config_dir* on *stack*."""
    import hashlib
    from unittest.mock import patch as _patch

    from kyvvu_claude import config as config_mod
    from kyvvu_claude import session_handlers as hooks, serve_hooks
    from kyvvu_claude import session as session_mod

    serve = ScriptedServe()

    loaded: dict[str, Any] = {"key": None}

    def _refresh_engine() -> None:
        """Point the scripted serve's engine at the session's cached policies.

        Read on every hook so a test that rewrites the cache sees the new set,
        but rebuilt only when the set actually changed: the engine holds the
        recorded history a path rule judges against, and rebuilding it per
        call would wipe that history.
        """
        from kyvvu_engine import PolicyEngine
        from kyvvu_engine.schemas import EvalContext

        from kyvvu_claude import policy_cache

        try:
            envelope = policy_cache.read(config_dir)
            policies = list(getattr(envelope, "policies", []) or [])
        except Exception:
            policies = []
        key = json.dumps(policies, sort_keys=True, default=str)
        if not policies:
            serve.engine = None
            loaded["key"] = None
            return
        if loaded["key"] == key and serve.engine is not None:
            return  # same set: keep the engine and its recorded history
        engine = PolicyEngine()
        engine.load_policies(policies)
        try:
            cfg = config_mod.load(config_dir)
            agent_id = cfg.agent_id or "agent-test-id"
            environment = cfg.environment or "development"
            risk = cfg.risk_classification or "limited"
        except Exception:
            agent_id, environment, risk = "agent-test-id", "development", "limited"
        serve.engine = (
            engine,
            EvalContext(
                agent_id=agent_id,
                environment=environment,
                risk_classification=risk,
            ),
        )
        loaded["key"] = key

    def _mark(session_id: str, root: Path) -> None:
        serve_dir = root / "serve"
        serve_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
        (serve_dir / f"{digest}.t").write_text("test-token", encoding="utf-8")
        (serve_dir / f"{digest}.s").write_text("", encoding="utf-8")

    real_client = serve_hooks._session_client
    real_start_serve = hooks._start_session_serve
    real_stop = hooks.serve_process.stop

    def _foreign(cd: Any) -> bool:
        # A module that installs the routing autouse must not claim sessions of
        # a *later* test whose config dir is its own: that session has no
        # scripted serve, and routing or starting one at it would deny where
        # the real behavior lets the cache (or a real spawned serve) decide.
        root = Path(cd) if cd is not None else config_dir
        return root != config_dir

    def _client(session_id: str, cfg: Any, cd: Any = None) -> "ScriptedServe":
        if _foreign(cd):
            return real_client(session_id, cfg, cd)
        root = Path(cd) if cd is not None else config_dir
        _mark(session_id, root)
        _refresh_engine()
        if session_mod.load_session(session_id, root) is None:
            # A test that fires a tool hook without a SessionStart still needs
            # the serve to read a task id. SessionStart would have left one;
            # model the identity it leaves (no history) so the hook routes.
            session_mod.create_session(session_id, config_dir=root)
        return serve

    def _stop(session_id: str, cd: Any, *, task_id: Any = None, agent_id: Any = None, **kwargs: Any) -> None:
        if _foreign(cd):
            return real_stop(session_id, cd, task_id=task_id, agent_id=agent_id, **kwargs)
        if task_id:
            serve.ended_tasks.append(task_id)

    real_active = hooks._served_session_active

    def _active(session_id: str, cd: Any) -> bool:
        # The serve-routed routing gate keys on the session's token marker,
        # which a serve-routed SessionStart leaves behind. A test that creates
        # its session directly (create_session) or fires a bare PreToolUse
        # never ran that start, so the token is written here -- the scripted
        # serve is this session's serve, and the gate routes at it -- unless
        # the session belongs to a different config dir (see _foreign).
        if _foreign(cd):
            return real_active(session_id, cd)
        root = Path(cd) if cd is not None else config_dir
        _mark(session_id, root)
        return True

    stack.enter_context(_patch.object(serve_hooks, "_session_client", _client))
    stack.enter_context(_patch.object(hooks.serve_process, "stop", _stop))
    stack.enter_context(_patch.object(hooks, "_served_session_active", _active))
    def _start_serve(session_id: str, cfg: Any, config_dir: Any = None) -> Any:
        if _foreign(config_dir):
            return real_start_serve(session_id, cfg, config_dir)
        return _client(session_id, cfg, config_dir)

    stack.enter_context(
        _patch.object(hooks, "_start_session_serve", _start_serve)
    )
    return serve
