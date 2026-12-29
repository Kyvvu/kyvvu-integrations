# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Core decorator integration functionality.

The :class:`Kyvvu` class is the primary entry point. It wraps
:class:`~kyvvu_engine.runner.KyvvuRunner` with agent registration,
task lifecycle management, and the ``@kv.step`` decorator.

Typical usage::

    kv = Kyvvu(api_url="http://localhost:8000", api_key="KvKey-...")
    kv.register_agent(
        name="Support Bot",
        purpose="Customer support automation",
    )

    task_id = kv.start_task()

    @kv.step(ActionKind.step_model)
    def chat(prompt: str) -> str:
        return llm.complete(prompt)

    result = chat("Hello")
    kv.end_task()

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""

from __future__ import annotations

import dataclasses
import logging
import os
import re
import threading
from collections import OrderedDict
from contextvars import Token
from itertools import islice
from typing import Any, Callable, Dict, List, NoReturn, Optional, Sequence, Union
from uuid import uuid4

from kyvvu_engine import KyvvuRunner, KyvvuSettings
from kyvvu_engine import ReportStatus
from kyvvu_engine import setup_logging as _setup_logging
from kyvvu_engine import (
    AAG_TASK_START_VERSION,
    TASK_BOUNDARY_KINDS,
    ActionKind,
    AgentProfile,
    Behavior,
    EvalContext,
    EvalResult,
    PolicyLoadState,
    PolicyStatus,
    Verb,
)
from kyvvu_engine import (
    MAX_COLLECTION_ITEMS,
    PlatformClient,
    capture_dict,
    capture_step_name,
    check_action_id,
    check_step_name,
    check_task_id,
    compliant_action_id,
    compliant_task_id,
    to_ijson_capture,
)
from kyvvu_templates import BehaviorTemplate, deep_merge
from pydantic import ValidationError

from kyvvu._registration import register_client
from kyvvu._task_context import _active_tools, _current_task_id
from kyvvu.exceptions import (
    KyvvuAPIError,
    KyvvuBlockedError,
    KyvvuConfigError,
    KyvvuKeyRevokedError,
    KyvvuRateLimitError,
    KyvvuTimeoutError,
    KyvvuValidationError,
)
from kyvvu._decorator import create_step_decorator
from kyvvu.schemas import AgentRegistrationPayload, RiskClassification
from kyvvu.templates import _DefaultTemplate, default_template

logger: logging.Logger = logging.getLogger(__name__)

#: The API URL an unconfigured client uses (``KyvvuSettings``' default).
_DEFAULT_API_URL = "https://platform.kyvvu.com"

# Every request the engine and this decorator integration make names the decorator integration. An
# integration built on it (kyvvu-langchain, kyvvu-crewai) registers itself
# after this import and so takes the X-Kyvvu-Client name.
register_client()

#: How many ended or expired task ids a client remembers, to refuse reopening them.
_CLOSED_TASK_LIMIT = 100_000

#: How many older tasks each new task checks for an eviction by the engine.
_CHECKS_PER_START = 4


def _marker_props(
    base: Optional[Dict[str, Any]],
    *,
    error: Optional[BaseException] = None,
    error_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Attach error details to a task marker's ``properties``.

    A task-boundary marker carries no ``input`` and no ``output`` — that is
    what lets a consumer read an absent ``output`` on a behavioral step as an
    *intended* action rather than sitting waiting for a result that is never
    coming (AAG ``docs/model.md`` §2.2). The marker kind conveys its state;
    error details live under ``properties.task``.

    Args:
        base: Existing properties to merge onto, if any.
        error: Exception whose message and type to record, if any.
        error_type: Override for the error type, e.g. ``blocked``.

    Returns:
        A new properties dict; ``base`` is not mutated.
    """
    task: Dict[str, Any] = {}
    if error is not None:
        # An exception message is captured text: coerce it (a lone surrogate
        # becomes U+FFFD) rather than fail the task's closing boundary over it.
        task["error"] = to_ijson_capture(str(error))
        task["error_type"] = error_type or type(error).__name__
    return deep_merge(base or {}, {"task": task}) if task else dict(base or {})


def get_current_task_id() -> Optional[str]:
    """Return the task_id active in the current context, or ``None``.

    This reads the ``ContextVar`` set by :meth:`Kyvvu.start_task` (or by
    framework adapters) and is safe to call from any thread or async task.
    Useful for advanced users who need to inspect the active task without
    a ``Kyvvu`` instance reference.

    Returns:
        The active task_id, or ``None`` if no task is active in this context.
    """
    return _current_task_id.get()



class Kyvvu:
    """Runtime compliance client for AI agents.

    Wraps :class:`~kyvvu_engine.runner.KyvvuRunner` with agent registration
    and task lifecycle management.

    There are two identity-acquisition paths for ``agent_id``:

    1. **Constructor path**: pass ``agent_id`` directly when you already
       have one (e.g. from Terraform, a config file, or the admin console).
    2. **Registration path**: omit ``agent_id`` and call
       :meth:`register_agent` to have the platform mint one.

    These paths are mutually exclusive on a single instance.

    Without an API key and without a manifest, the client uses the example of the
    integration in use and says so in the log. The examples of the decorator,
    LangChain and CrewAI block tool calls unless their names are declared.
    Pass ``declared_tools`` to the constructor (or set ``KV_DECLARED_TOOLS``)
    to declare tools without registering. A declaration passed to
    :meth:`register_agent` takes precedence when registration is used.

    Args:
        api_url: Base URL of the Kyvvu API (e.g. ``"http://localhost:8000"``).
            Can also be set via the ``KV_API_URL`` environment variable.
        api_key: Bearer API key (``KvKey-...``). Can also be set via
            ``KV_API_KEY``.
        agent_key: Agent identifier used by the runner to fetch policies.
        agent_id: Pre-provisioned agent identifier. When supplied, no
            :meth:`register_agent` call is needed. Mutually exclusive
            with :meth:`register_agent`. Without an API key it defaults to
            *agent_key*, with ``-`` for every character an ID cannot hold.
        declared_tools: Tool names this agent may invoke, including offline.
            Defaults to ``KV_DECLARED_TOOLS`` (comma-separated).
        read_only_tools: Tool names whose callback events are reads.
        write_tools: Tool names explicitly classified as writes.
        policies: Inline policy set in local mode. Ignored with an API key.
        policy_file: Local manifest path. Ignored with an API key. Without it,
            ``KV_POLICY_FILE`` and *policies*, the example of the integration in use.
        environment: Deployment environment string. Use :class:`Environment`
            constants. Precedence: this argument, then ``KV_ENVIRONMENT``,
            then the default ``"production"`` (the same default the engine's
            :class:`~kyvvu_engine.settings.KyvvuSettings` has). Set
            ``KV_ENVIRONMENT=development`` for local work.
        risk_classification: EU AI Act risk tier. Use
            :class:`RiskClassification` constants. Defaults to ``"minimal"``.
        agent_version: Optional version of this agent, recorded on task starts.
        framework: Optional framework name, recorded on task starts.
        log_location: Print (``"stdout"``), a local file path, or the platform. Omit it and the default ``"auto"``
            follows the policy source: a client configured to fetch its
            policies from the platform sends its steps there too, so they
            appear on the dashboard's Logs page. An offline run
            resolves to ``"stdout"`` instead.
        log_format: Exporter format (retained for compatibility).
        template: Template for the decorator integration and for
            ``start_task`` and friends. A :class:`BehaviorTemplate` replaces
            the built-in; the default :data:`kyvvu.default_template` means
            ``KV_TEMPLATE_LOCATION`` if set, else the built-in; ``None`` means
            no template (``@kv.step`` and ``add_step`` still work, built from
            their arguments; ``start_task`` refuses). A template must cover
            all four ``task.*`` types, checked at construction. Framework
            integrations use their own template, not this one, for the
            boundaries they open.
        settings: Pre-built :class:`~kyvvu_engine.settings.KyvvuSettings`.
            When supplied, individual keyword arguments are ignored.
        timeout: HTTP request timeout in seconds (default 10).

    Example::

        kv = Kyvvu(api_url="http://...", api_key="KvKey-...", agent_key="my-bot")
        kv.register_agent(name="My Bot")

        task_id = kv.start_task()
        try:
            result = my_agent_function()
        finally:
            kv.end_task()
    """

    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        agent_key: Optional[str] = None,
        agent_id: Optional[str] = None,
        environment: Optional[str] = None,
        risk_classification: str = RiskClassification.MINIMAL,
        *,
        agent_version: Optional[str] = None,
        framework: Optional[str] = None,
        declared_tools: Optional[List[str]] = None,
        read_only_tools: Optional[Sequence[str]] = None,
        write_tools: Optional[Sequence[str]] = None,
        policies: Optional[List[Dict[str, Any]]] = None,
        policy_file: Optional[str] = None,
        log_location: Optional[str] = None,
        log_format: Optional[str] = None,
        template: Union[BehaviorTemplate, _DefaultTemplate, None] = default_template,
        settings: Optional[KyvvuSettings] = None,
        timeout: int = 10,
    ) -> None:
        """Configure a client and its policy, logging and behavior sources."""
        if not logging.root.handlers:
            _setup_logging()

        if settings is not None:
            self._settings: KyvvuSettings = settings
        else:
            # Only pass what the caller actually supplied. Passing ``None``
            # through would override ``KyvvuSettings``' env-var
            # ``default_factory`` with ``None``, so an agent built as
            # ``Kyvvu(api_key=..., agent_key=...)`` with ``KV_API_URL`` (or any
            # of the three) exported in its environment would be told those
            # settings were missing — while they were in fact set. The
            # documented env-var precedence lives in ``KyvvuSettings``; this
            # constructor must not quietly outrank it.
            kwargs: Dict[str, Any] = {
                "http_timeout_seconds": timeout,
            }
            for name, value in (
                ("api_url", api_url),
                ("api_key", api_key),
                ("agent_key", agent_key),
                ("environment", environment),
                ("declared_tools", declared_tools),
                ("policies", policies),
                ("policy_file", policy_file),
                ("log_location", log_location),
                ("log_format", log_format),
            ):
                if value is not None:
                    kwargs[name] = value
            self._settings = KyvvuSettings(**kwargs)
        self._risk_classification: str = risk_classification
        self._agent_version = agent_version
        self._framework = framework
        if not self._settings.agent_key:
            import getpass
            import platform

            hostname = platform.node().split(".")[0].lower()
            username = getpass.getuser().lower()
            self._settings = dataclasses.replace(
                self._settings,
                agent_key=f"{framework or 'decorator'}-{hostname}-{username}",
            )
        self._read_only_tools = frozenset(read_only_tools or ())
        self._write_tools = frozenset(write_tools or ())
        self._purpose: Optional[str] = None
        self._runner: Optional[KyvvuRunner] = None
        # Guards the lazy construction in `runner`: two threads that reach it
        # first together must not each build a runner, or a task started on
        # the one that loses is unknown to the one that stays.
        self._runner_lock = threading.Lock()
        # The integration whose example is the local default; None until one attaches.
        self._example_package: Optional[str] = None
        self._registration_result: Optional[EvalResult] = None

        # Identity
        self.agent_id: Optional[str] = agent_id
        self._agent_id_from_constructor: bool = agent_id is not None
        if agent_id is None and not self._settings.api_key:
            # Nothing registers a local agent, so its key is also its ID.
            self.agent_id = re.sub(r"[^A-Za-z0-9._:-]", "-", self._settings.agent_key or "")[:255]

        # Declared tools feed EvalContext even when this agent is never registered.
        self._declared_tools: Optional[List[str]] = self._settings.declared_tools

        # Instance-level task tracking — survives across async contexts.
        # Multiple concurrent tasks are allowed (one per user/session).
        # The ContextVar is a per-context cache; _is_open() decides, not this set.
        self._active_tasks: set[str] = set()
        # Tasks whose start the engine has recorded, next to be checked first.
        self._started_tasks: OrderedDict[str, None] = OrderedDict()
        self._task_lock = threading.RLock()
        self._hard_blocks: Dict[str, KyvvuBlockedError] = {}
        self._call_ids: Dict[str, set[str]] = {}
        self._pending_gate_intents: Dict[str, Dict[str, Behavior]] = {}
        # A run that pauses leaves its task open under the key of its conversation.
        self._paused_tasks: Dict[str, str] = {}
        # The waiting gate of each question, by task and by the request of the integration that asked.
        self._gate_requests: Dict[str, Dict[str, str]] = {}
        # Ended or expired task ids (bounded, oldest forgotten first). A task_id is never
        # reused: start_task refuses these.
        # Value: whether this client ended the task.
        self._closed_tasks: OrderedDict[str, bool] = OrderedDict()

        # Template resolution: a template replaces the built-in; the default
        # sentinel means KV_TEMPLATE_LOCATION if set, else the built-in; None
        # means no template (the decorator builds from its arguments and
        # start_task refuses). Validated here, not at the first task.
        from kyvvu.integrations._base import _resolve_optional_template

        self._template: Optional[BehaviorTemplate] = _resolve_optional_template(
            template, "decorator", template_location=self._settings.template_location
        )
        if self._template is not None:
            from kyvvu.integrations._base import (
                COVERED_BOUNDARY_KINDS,
                _check_boundary_coverage,
            )

            _check_boundary_coverage(
                self._template,
                {t: ({},) for t in COVERED_BOUNDARY_KINDS},
                "Kyvvu",
            )

        # Bound decorator factory
        self._step_factory: Callable[..., Callable[..., Any]] = create_step_decorator(self, self._template)

    # ------------------------------------------------------------------
    # Runner access
    # ------------------------------------------------------------------

    def _policy_settings(self) -> KyvvuSettings:
        """Platform credentials select only platform policies; local uses an example."""
        settings = self._settings
        if settings.api_key:
            return dataclasses.replace(settings, policies=None, policy_file="",
                                       explicit_fields=frozenset({"api_url", "api_key", "agent_key"}))
        if not self._needs_example():
            return settings
        from importlib import resources

        package = self._example_package or "kyvvu"
        logger.warning(
            "No manifest is set, so the example of %s is used. "
            "Set policy_file= or KV_POLICY_FILE to use your own.", package,
        )
        return dataclasses.replace(
            settings,
            policy_file=str(resources.files(package) / "manifests" / "example.yaml"),
            explicit_fields=frozenset({"policy_file"}),
        )

    def _needs_example(self) -> bool:
        """Whether there is no API key and the user set no policies."""
        settings = self._settings
        return not settings.api_key and settings.policies is None and not settings.policy_file.strip()

    def _use_example(self, package: str) -> None:
        """Make the example of *package* the local default, unless another one is in use."""
        if not self._needs_example():
            return
        with self._runner_lock:
            if self._example_package is None and self._runner is None:
                self._example_package = package
            current = self._example_package or "kyvvu"
        if package != current:
            logger.warning(
                "This client already uses the example of %s, so the example of %s is not used. "
                "Set policy_file= or KV_POLICY_FILE to choose a manifest.", current, package,
            )

    @property
    def runner(self) -> KyvvuRunner:
        """Lazy-initialised :class:`~kyvvu_engine.runner.KyvvuRunner`.

        Returns:
            The shared KyvvuRunner instance.
        """
        runner = self._runner
        if runner is None:
            with self._runner_lock:
                runner = self._runner
                if runner is None:
                    runner = KyvvuRunner(self._policy_settings())
                    self._runner = runner
        return runner

    @property
    def registration_result(self) -> Optional[EvalResult]:
        """The outcome of the last :meth:`register_agent` policy evaluation.

        ``register_agent`` evaluates the ``agent_registration`` policies and
        raises :class:`~kyvvu.exceptions.KyvvuBlockedError` on a block, but a
        *warn* outcome only reaches ``warnings.warn`` and the incident sink,
        and its return value is the platform's response, not the evaluation.
        This is where a caller reads which policies warned -- to show them in
        its own interface, say -- without parsing a warning message.

        Set on every path that evaluates: a live registration, a cached one
        and the stale-cache fallback. A block sets it to the blocking result
        (the same object as the exception's ``result``) before raising. A
        registration that fails before evaluating -- a refused request, an
        unreachable API with no cache -- leaves it ``None``, never the
        previous call's outcome.

        Returns:
            The :class:`~kyvvu_engine.schemas.EvalResult` of the last
            registration evaluation, or ``None`` when the last
            ``register_agent`` call did not reach one (or none was made).
        """
        return self._registration_result

    def _evaluate_registration(
        self, agent_data: Dict[str, Any], context: EvalContext,
    ) -> EvalResult:
        """Evaluate registration policies and keep the outcome.

        Args:
            agent_data: Registration data the policies read.
            context: Evaluation context for this agent.

        Returns:
            The runner's result, also stored as :attr:`registration_result`.

        Raises:
            KyvvuBlockedError: If a policy blocks the registration; the
                blocking result is stored first.
        """
        try:
            result = self.runner.evaluate_registration(agent_data, context)
        except KyvvuBlockedError as exc:
            self._registration_result = exc.result
            raise
        self._require_platform_policies()
        self._registration_result = result
        return result

    def _require_platform_policies(self) -> None:
        """A platform client cannot start without an answer or a cached set."""
        if self._settings.api_key and self.runner.policy_status().load_state is PolicyLoadState.unavailable:
            raise KyvvuConfigError("Platform policies unavailable and no cached policy set; agent cannot start")

    # ------------------------------------------------------------------
    # Policy load state
    # ------------------------------------------------------------------

    def flush(self, timeout: Optional[float] = None) -> bool:
        """Wait for queued incident and trace reports to be attempted.

        ``end_task()`` and policy violations only *enqueue* their reports; a
        background worker sends them, so neither waits on the network.
        Call this before a short-lived script exits if you need the trace to
        have left the process. It is also run automatically at interpreter
        exit, bounded by ``KV_REPORT_EXIT_FLUSH_SECONDS`` (default 2). A hard
        kill (``SIGKILL``) can lose reports still in the queue.

        Does not start a runner: a client that never governed a step has
        nothing queued and returns ``True`` at once.

        Args:
            timeout: Seconds to wait. ``None`` waits until the queue is empty.

        Returns:
            ``True`` when every report queued so far has been *attempted*,
            ``False`` when the deadline passed first. ``True`` does not mean
            the platform acknowledged anything: a send that failed was still
            attempted, and is logged rather than reported here.
        """
        if self._runner is None:
            return True
        return bool(self._runner.flush(timeout))

    def report_status(self) -> Optional[ReportStatus]:
        """Return the outbound report queue counters, or ``None`` before first use.

        ``dropped`` counts reports refused because the queue
        (``KV_REPORT_QUEUE_SIZE``, default 1000) was full.
        """
        if self._runner is None:
            return None
        return self._runner.report_status()

    def policy_status(self) -> PolicyStatus:
        """Return what this client is currently enforcing, and why.

        A policy *count* cannot tell an agent with nothing assigned apart from
        an agent whose policy fetch failed. In platform mode an empty answer
        allows every step, while a failed fetch with no cache prevents startup. Read
        :attr:`~kyvvu_engine.schemas.PolicyStatus.load_state` for that
        distinction. A policy set that contains a policy which cannot be loaded
        is not a third case: it raises
        :class:`~kyvvu_engine.errors.PolicyLoadError` out of the load,
        so there is no partly loaded set to inspect.

        The state reflects the last load. Policies are fetched lazily on the
        first governed step, so call this after
        :meth:`register_agent` (or after a step has run) rather than straight
        after construction, or the answer will be
        :attr:`~kyvvu_engine.schemas.PolicyLoadState.unavailable` simply
        because nothing has been loaded yet.

        Returns:
            The runner's :class:`~kyvvu_engine.schemas.PolicyStatus`.

        Example::

            from kyvvu import PolicyLoadState

            GOVERNED = (PolicyLoadState.enforcing, PolicyLoadState.stale_cache)
            if kv.policy_load_state not in GOVERNED:
                raise SystemExit("refusing to run ungoverned")

        ``stale_cache`` belongs in that set: it means policies *are* being
        enforced but the platform could not be reached to confirm they are
        current. Treating it as ungoverned would take an agent down over a
        transient API blip. Only ``none_configured`` and ``unavailable``
        mean nothing is being enforced.

        ``registration_blocked`` is a separate question: whether the agent's
        registration is blocked by a policy. The runner holds what
        :meth:`register_agent` evaluated and evaluates it again whenever a
        policy refresh changes the agent's ``agent_registration`` policies, so
        a manifest assigned to a running agent applies without registering
        again. While blocked, every step raises
        :class:`~kyvvu.exceptions.KyvvuBlockedError` naming the policies in
        ``registration_blocked_by``; a later evaluation that passes clears it.
        """
        return self.runner.policy_status()

    @property
    def policy_load_state(self) -> PolicyLoadState:
        """The :class:`~kyvvu_engine.schemas.PolicyLoadState` of the last load.

        Shorthand for ``kv.policy_status().load_state``. The three states that
        mean *nothing is being enforced* are ``none_configured`` and
        ``unavailable``; ``enforcing`` and ``stale_cache``
        both mean at least one policy is in effect. See
        :meth:`policy_status` for the check to write.
        """
        return self.policy_status().load_state

    # ------------------------------------------------------------------
    # Decorator property
    # ------------------------------------------------------------------

    @property
    def step(self) -> Callable[..., Callable[..., Any]]:
        """Decorator factory for instrumenting agent steps.

        Returns:
            ``step(kind, verb=None, ...)`` callable.

        Example::

            @kv.step(ActionKind.step_resource, Verb.GET)
            def fetch_data(url):
                return requests.get(url).json()
        """
        return self._step_factory

    # ------------------------------------------------------------------
    # Agent registration
    # ------------------------------------------------------------------

    def register_agent(
        self,
        name: Optional[str] = None,
        purpose: Optional[str] = None,
        owner_id: Optional[str] = None,
        declared_tools: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        description: Optional[str] = None,
        store_metadata: bool = False,
    ) -> Dict[str, Any]:
        """Register this agent with the Kyvvu API.

        Posts to ``POST /api/v1/agents``. Sets :attr:`agent_id` from the
        platform response, then evaluates policies whose enforcement point
        is ``agent_registration`` in-process via the engine, using the current
        registration metadata even when the platform does not store it.

        **Caching:** Successful registrations are cached on disk at
        ``~/.kyvvu/registrations/<agent_key>.json``.  On subsequent
        startups, if the registration payload has not changed, the cached
        ``agent_id`` is reused without a network call.  Set the
        ``KV_REGISTRATION_TTL`` environment variable (e.g. ``"24h"``,
        ``"7d"``) to force periodic re-registration.

        **Retry:** Transient failures (5xx, timeouts, connection errors)
        are retried up to 3 times with exponential backoff (1 s, 3 s,
        9 s).  Uses ``time.sleep()`` — blocks the calling thread.

        **Stale fallback:** If all retries fail and a stale cache exists,
        the cached ``agent_id`` is used with a warning. The cached response
        is evaluated with the current metadata against the available
        ``agent_registration`` policies;
        a blocking policy still prevents registration. With no cache at all
        (a first run, or an ephemeral ``HOME``) there is nothing to fall back
        on and the error is raised: registration fails closed, and its message
        names the URL tried and the offline alternatives.

        Mutually exclusive with passing ``agent_id`` to the constructor.

        ``agent_key``, ``environment``, and ``risk_classification`` are
        taken from the constructor -- they are not parameters here.

        Args:
            name: Human-readable display name.
            purpose: Description of what the agent does.
            owner_id: Owner contact string.
            declared_tools: List of tool/step names this agent may invoke.
            metadata: Extra key-value pairs stored with the agent. Must be
                I-JSON; registration policies read it, so it is refused
                rather than converted.
            description: Free-text description of the agent.
            store_metadata: When True, name/purpose/owner_id/maintainer_id/
                metadata are stored in Kyvvu's cloud. When False (default),
                only the opaque agent ID and operational fields are stored
                server-side.

        Returns:
            API response dict (includes ``"agent_id"``, ``"agent_key"``, etc.).

        Raises:
            KyvvuConfigError: If ``agent_id`` was passed to constructor,
                or if ``api_url`` / ``api_key`` is not configured.
            KyvvuValidationError: If ``metadata`` is not I-JSON.
            KyvvuAPIError: On HTTP errors (after retries exhausted, with
                no stale cache available).
            KyvvuKeyRevokedError: On HTTP 401 (immediate, no retry).
            KyvvuRateLimitError: On HTTP 429 (immediate, no retry).
            KyvvuTimeoutError: On connection timeout (after retries
                exhausted, with no stale cache available).
            KyvvuBlockedError: If an ``agent_registration`` policy blocks the
                response, including when using a stale cache.
        """
        if self._agent_id_from_constructor:
            raise KyvvuConfigError(
                "agent_id was passed to Kyvvu() \u2014 do not call register_agent() "
                "as well; pick one identity-acquisition path"
            )

        if not self._settings.api_url:
            raise KyvvuConfigError("api_url is required to register an agent")
        if not self._settings.api_key:
            raise KyvvuConfigError("api_key is required to register an agent")

        # Cleared first, so a call that fails before evaluating never leaves
        # the previous call's outcome looking current.
        self._registration_result = None

        if declared_tools is not None:
            self._declared_tools = declared_tools

        agent_key = self._settings.agent_key or ""
        metadata = {"integration": self._framework or "decorator", **(metadata or {})}
        payload = AgentRegistrationPayload(
            agent_key=agent_key,
            name=name,
            purpose=purpose,
            owner_id=owner_id,
            risk_classification=self._risk_classification,
            environment=self._settings.environment,
            declared_tools=self._declared_tools,
            metadata=metadata,
            description=description,
            store_metadata=store_metadata,
        )
        payload.validate()
        # Registration policies read the metadata and an incident may quote
        # it, so it must be I-JSON. It is refused, not coerced, for the reason
        # add_step refuses non-I-JSON properties: a silent conversion could
        # change a decision. Coercion would change it; equality means it is.
        if metadata is not None and to_ijson_capture(metadata) != metadata:
            raise KyvvuValidationError(
                "register_agent metadata must be I-JSON (RFC 7493): string keys; "
                "lists, not tuples or sets; no NaN or Infinity; integers within "
                "+-(2**53 - 1); no datetimes, bytes or other objects; no lone "
                "surrogates. Convert such values to strings first."
            )

        profile = AgentProfile(
            name=payload.name,
            purpose=payload.purpose,
            owner_id=payload.owner_id,
            maintainer_id=payload.maintainer_id,
            description=payload.description,
            declared_tools=payload.declared_tools,
            metadata=payload.metadata or {},
            store_metadata=payload.store_metadata,
        )
        try:
            registration = PlatformClient(self._settings).register_agent(
                profile, risk_classification=self._risk_classification,
            )
        except PlatformClient.KeyRevokedError as exc:
            detail = str(exc).removeprefix("API key revoked or rejected: ")
            raise KyvvuKeyRevokedError(
                self._key_rejected_message(detail), response={"detail": detail},
            ) from exc
        except PlatformClient.RateLimitError as exc:
            raise KyvvuRateLimitError(str(exc), retry_after=exc.retry_after) from exc
        except PlatformClient.APIError as exc:
            error_type = KyvvuTimeoutError if isinstance(exc, PlatformClient.TimeoutError) else KyvvuAPIError
            message = str(exc)
            if exc.status_code is None:
                message += (
                    f". Registration at {self._settings.api_url} failed. There is no cached registration for "
                    f"agent_key {agent_key!r} to fall back on, so the agent "
                    "cannot start: a first run needs the platform. Check "
                    "KV_API_URL (api_url) and your network. To run without the "
                    "platform on purpose, pass agent_id= and policies= (or set "
                    "KV_POLICY_FILE) instead of calling register_agent(), or "
                    "try `kyvvu try`."
                )
            raise error_type(message, status_code=exc.status_code) from None

        self.agent_id = registration.agent_id
        if registration.source == "platform":
            logger.info("Agent registered: agent_id=%s", self.agent_id)
        elif registration.source == "cache":
            logger.info("Agent registered from cache: agent_id=%s", self.agent_id)
        else:
            logger.warning("Agent registered from stale cache: agent_id=%s", self.agent_id)
        context = self.make_eval_context(self.agent_id)
        self._evaluate_registration(registration.evaluation_data, context)
        self._purpose = purpose if store_metadata else None
        return registration.response

    def _key_rejected_message(self, detail: str) -> str:
        """Say which platform refused the key, and the likeliest reason.

        "Rejected or revoked" sent people looking for a revoked key when the
        key was fine and the URL was not: a key from one environment (say
        ``platform-dev``) used against another, most often because
        ``KV_API_URL`` was unset and the default production URL was used. So
        name the URL, and when it is the unconfigured default, say so.

        Args:
            detail: The response body, quoted as the server's reason.

        Returns:
            The message for ``KyvvuKeyRevokedError``.
        """
        base = self._settings.api_url
        message = f"API key rejected by {base}: {detail}."
        if not os.environ.get("KV_API_URL") and base == _DEFAULT_API_URL:
            return (
                f"{message} Is this key for another environment? KV_API_URL "
                f"is unset, so the default {base} was used: set KV_API_URL "
                "to the platform that issued the key. Otherwise the key may "
                "have been revoked; create a new one under Workspace \u2192 "
                "API Keys."
            )
        return (
            f"{message} Check that the key was issued by {base} (KV_API_URL "
            "/ api_url) and has not been revoked (Workspace \u2192 API Keys)."
        )

    # ------------------------------------------------------------------
    # Task lifecycle — programmatic API
    # ------------------------------------------------------------------

    @property
    def current_task_id(self) -> Optional[str]:
        """The task_id active in the current context, or ``None``."""
        return _current_task_id.get()

    @property
    def active_task_ids(self) -> frozenset[str]:
        """Identifiers of tasks this client still has open."""
        return frozenset(filter(self._is_open, frozenset(self._active_tasks)))

    def task_ended(self, task_id: str) -> bool:
        """Whether this client closed *task_id*; false if it does not remember."""
        return self._closed_tasks.get(task_id, False)

    def _is_open(self, task_id: str) -> bool:
        """Whether *task_id* is open here; forgets it if the engine has evicted it."""
        with self._task_lock:
            if task_id in self._started_tasks and not self.runner.is_task_open(task_id):
                self._forget_task(task_id, ended=False)
            return task_id in self._active_tasks

    @property
    def declared_tools(self) -> Optional[List[str]]:
        """Tool names sent in the agent registration and evaluation context."""
        return list(self._declared_tools) if self._declared_tools is not None else None

    @property
    def read_only_tools(self) -> frozenset[str]:
        """Tools declared as reads for framework callback classification."""
        return self._read_only_tools

    @property
    def write_tools(self) -> frozenset[str]:
        """Tools declared as writes for framework callback classification."""
        return self._write_tools

    def set_declared_tools(self, tools: Sequence[str]) -> None:
        """Set tool declarations found by a framework before registration."""
        self._declared_tools = list(tools)

    @property
    def max_collection_items(self) -> int:
        """Maximum number of callback items captured in an input list."""
        return MAX_COLLECTION_ITEMS

    @staticmethod
    def merge_properties(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
        """Merge declared callback properties over template defaults."""
        merged: Dict[str, Any] = deep_merge(base, overlay)
        return merged

    @staticmethod
    def capture_step_name(value: Any, fallback: str = "unnamed") -> str:
        """Normalise a framework-supplied name into a valid ``step_name``; never raises.

        Control characters become U+FFFD, a name over 255 characters is cut to
        254 plus ``"…"``, and an empty one becomes *fallback*.
        """
        return capture_step_name(value, fallback)

    @staticmethod
    def compliant_task_id(raw: Any) -> str:
        """Map a framework-supplied id to a valid ``task_id``; never raises.

        A valid id is returned unchanged; anything else becomes ``"x-"`` plus
        32 hex digits of its SHA-256. Deterministic, so the same raw id always
        maps to the same task_id.
        """
        return compliant_task_id(raw)

    @staticmethod
    def compliant_action_id(raw: Any) -> str:
        """Map a framework-supplied id to a valid ``action_id``; never raises."""
        return compliant_action_id(raw)

    @staticmethod
    def capture_value(value: Any) -> Any:
        """Coerce a captured framework value to I-JSON; never raises.

        The conversions are listed in :func:`kyvvu_engine.to_ijson_capture`. For framework
        integrations: what a callback hands over is not the caller's to fix,
        and recording it must not fail the host's call.
        """
        return to_ijson_capture(value)

    @staticmethod
    def capture_payload(value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Coerce a captured ``input`` / ``output`` dict to I-JSON; ``None`` stays ``None``."""
        return capture_dict(value)

    def push_task_context(self, task_id: str) -> Token[Optional[str]]:
        """Select an open task for a callback and return its restore token."""
        self.require_open_task(task_id)
        return _current_task_id.set(task_id)

    def pop_task_context(self, token: Token[Optional[str]]) -> None:
        """Restore the task selected before a callback."""
        _current_task_id.reset(token)

    def require_open_task(self, task_id: str) -> None:
        """Raise unless *task_id* is a task this client has open.

        Every write into a task -- a step, ``task.idle``, ``task.end``,
        ``task.error`` -- goes through this check. A task is open between
        :meth:`start_task` and :meth:`end_task` / :meth:`error_task` **on this
        client instance**, in this process. Writing into anything else would
        start a second, independently numbered record of the task: after it
        ended, or from another process that never opened it. Neither is
        supported in 1.0; how a task may be continued elsewhere is left to a
        later version to define, which is why it is refused rather than
        tolerated. A task the engine has evicted is no longer open either.

        This refuses; it never guesses. It does not pick another open task,
        and the caller still names the task (by context or ``task_id=``).

        Raises:
            KyvvuConfigError: If *task_id* is not open in this client.
        """
        if not self._is_open(task_id):
            raise KyvvuConfigError(
                f"task {task_id!r} is not open in this client. A task accepts "
                f"steps only from the client that started it, between "
                f"start_task() and end_task()/error_task(); it cannot be "
                f"continued after it has ended or expired, or from another process. "
                f"Start a new task instead."
            )

    def clear_active_tools(self) -> None:
        """Clear tool callback state when a framework opens a new task."""
        _active_tools.set(())

    def enter_tool(self, name: str, run_id: str) -> None:
        """Mark a framework tool as running in this context."""
        _active_tools.set(_active_tools.get() + ((name, run_id),))

    def exit_tool(self, run_id: str) -> None:
        """Remove a completed framework tool from this context."""
        _active_tools.set(tuple(t for t in _active_tools.get() if t[1] != run_id))

    def make_eval_context(
        self, agent_id: str, task_id: Optional[str] = None
    ) -> EvalContext:
        """Build an :class:`EvalContext` from this instance's settings.

        Collapses the otherwise-identical EvalContext construction used by
        register_agent / start_task / end_task / error_task / add_step.

        Args:
            agent_id: Agent identifier for the context.
            task_id: Task identifier, or ``None`` for evaluation at the
                ``agent_registration`` enforcement point (which has no task).

        Returns:
            A populated :class:`EvalContext`.
        """
        return EvalContext(
            agent_id=agent_id,
            task_id=task_id,
            environment=self._settings.environment,
            risk_classification=self._risk_classification,
            agent_allowed_tools=self._declared_tools,
        )

    def _agent_context(self, framework: Optional[str] = None) -> Dict[str, str]:
        """Return known registration context for a task.start marker."""
        agent = {
            "risk_classification": self._risk_classification,
            "environment": self._settings.environment,
        }
        if self._purpose is not None:
            agent["purpose"] = self._purpose
        if self._agent_version is not None:
            agent["version"] = self._agent_version
        resolved_framework = framework or self._framework
        if resolved_framework is not None:
            agent["framework"] = resolved_framework
        return agent

    def start_task(
        self,
        task_id: Optional[str] = None,
        *,
        context: Optional[Dict[str, Any]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        _template: Optional[BehaviorTemplate] = None,
        _framework: Optional[str] = None,
    ) -> str:
        """Start a new compliance task.

        Multiple concurrent tasks are allowed on the same instance (e.g.
        one per user session in a web application).

        Args:
            task_id: Optional task identifier: letters, digits and
                ``. _ : -`` only, 1-100 characters. Auto-generated (UUID4) if
                omitted. **A task_id must never be reused**: one that is open
                in this client is refused, and one that has ended, or was used
                by another process, must not be passed again -- the platform
                would receive two unrelated records under one identifier.
            context: Event context dict for template matching.
            properties: Caller overrides merged on top of template defaults.
            meta: Engine-reserved multi-agent correlation fields.
            _template: Internal. A framework integration passes its own
                template so that it, not this client's decorator template,
                builds the task boundaries the integration opens.

        Returns:
            The active task_id.

        Raises:
            KyvvuConfigError: If agent_id is missing, *task_id* is already open
                in this client or has already ended or expired, or this client was
                built with ``template=None`` and no integration template is
                passed.
            KyvvuValidationError: If *task_id* is not letters, digits and
                ``. _ : -`` only, 1-100 characters. It is refused, not mapped.
            KyvvuBlockedError: If the task.start step is blocked by policy
                (both ContextVar and instance state are rolled back).
        """
        agent_id = self.agent_id
        if agent_id is None:
            raise KyvvuConfigError("no agent_id \u2014 either pass agent_id to Kyvvu() or call register_agent()")

        tid: str = str(uuid4()) if task_id is None else self._check_task_id(task_id)
        if self._is_open(tid):
            # A second task.start into an open task would restart its record.
            raise KyvvuConfigError(
                f"task {tid!r} is already open in this client; a task is "
                f"started once. Select it with kv.resume_task({tid!r}) to "
                f"keep working on it, or start a task with a new task_id."
            )
        self._refuse_closed_task(tid)
        # Set both BEFORE Behavior construction. Everything from here to a
        # successful evaluate() is covered by rollback: `_build_task_behavior`
        # and `make_eval_context` can raise too (Behavior now forbids unknown
        # fields and validates (kind, verb) pairs), and a half-registered
        # task would attribute later steps to a task that never started.
        #
        # `_current_task_id.set()` returns a token; resetting with it RESTORES
        # whatever task was current before, instead of clobbering an outer
        # task's context with None.
        self._active_tasks.add(tid)
        _token = _current_task_id.set(tid)

        try:
            behavior = self._build_task_behavior(
                ActionKind.task_start,
                agent_id,
                tid,
                context=context,
                properties=properties,
                meta=meta,
                template=_template,
                framework=_framework,
            )
        except Exception:
            self._active_tasks.discard(tid)
            _current_task_id.reset(_token)
            raise

        def blocked_error(exc: KyvvuBlockedError) -> Behavior:
            return self._build_task_behavior(
                ActionKind.task_error,
                agent_id,
                tid,
                properties=_marker_props(None, error=exc, error_type="blocked"),
                template=_template,
            )

        self._open_task(
            behavior,
            blocked_error=blocked_error,
            on_failure=lambda: _current_task_id.reset(_token),
        )
        return tid

    def _open_task(
        self,
        behavior: Behavior,
        *,
        blocked_error: Callable[[KyvvuBlockedError], Behavior],
        on_failure: Callable[[], None],
    ) -> None:
        """Evaluate and record a ``task.start``; the task is already in the open set.

        Shared by :meth:`start_task` and :meth:`add_step`. A block records the
        ``task.start`` and a ``task.error`` built by *blocked_error*, so the
        audit trail is flushed, then closes the task. Any failure removes the
        task from the open set and calls *on_failure* before re-raising.
        """
        tid = behavior.task_id
        try:
            self.runner.evaluate(behavior, self.make_eval_context(behavior.agent_id, tid))
            self._require_platform_policies()
        except KyvvuBlockedError as exc:
            # Record the blocked task.start + task.error so the audit trail is flushed.
            try:
                self.runner.record(behavior)
                self.runner.record(blocked_error(exc))
                self.runner.end_task(tid)
            except Exception:
                logger.warning(
                    "Failed to flush audit trail for blocked task.start %s", tid,
                    exc_info=True,
                )
            self._forget_task(tid)
            on_failure()
            raise
        except Exception:
            # Any other failure — a ValidationError from an unloadable cached
            # policy, an invalid Behavior, a broken rule — must roll back too.
            self._active_tasks.discard(tid)
            on_failure()
            raise
        try:
            self.runner.record(behavior)
        except Exception:
            self._active_tasks.discard(tid)
            on_failure()
            raise
        self._task_started(tid)

    def _task_started(self, task_id: str) -> None:
        """Note a recorded ``task.start``, then check a few older tasks for eviction."""
        with self._task_lock:
            if task_id in self._active_tasks:
                self._started_tasks[task_id] = None
            for checked in list(islice(self._started_tasks, _CHECKS_PER_START)):
                self._started_tasks.move_to_end(checked)
                self._is_open(checked)

    def _forget_task(self, task_id: str, *, ended: bool = True) -> None:
        """Drop all state of a closed or evicted task and refuse its id from now on."""
        with self._task_lock:
            self._active_tasks.discard(task_id)
            self._started_tasks.pop(task_id, None)
            self._hard_blocks.pop(task_id, None)
            self._call_ids.pop(task_id, None)
            self._pending_gate_intents.pop(task_id, None)
            self._gate_requests.pop(task_id, None)
            for key in [key for key, paused in self._paused_tasks.items() if paused == task_id]:
                del self._paused_tasks[key]
            self._closed_tasks[task_id] = ended
            if len(self._closed_tasks) > _CLOSED_TASK_LIMIT:
                self._closed_tasks.popitem(last=False)

    def _refuse_closed_task(self, task_id: str) -> None:
        """Raise if *task_id* has already ended or expired in this client.

        The memory of these ids is bounded, so a very old id may no longer be
        recognised; a task_id must still never be reused. The runner keeps
        the same refusal for every write, which also covers a task its
        sweeper evicted.
        """
        if task_id in self._closed_tasks:
            raise KyvvuConfigError(
                f"task {task_id!r} has already ended or expired in this client; a task_id "
                f"is never reused. Start a task with a new task_id."
            )

    @staticmethod
    def _check_task_id(task_id: str) -> str:
        """Return *task_id* if it fits the ``task_id`` grammar.

        Letters, digits and ``. _ : -``, 1-100 characters. Checked before
        anything is recorded, so a bad id leaves no trace.

        Raises:
            KyvvuValidationError: Naming the id and the rule.
        """
        try:
            return check_task_id(task_id)
        except ValueError as exc:
            raise KyvvuValidationError(str(exc)) from None

    def resume_task(self, task_id: str) -> None:
        """Set the active task for the current request context.

        Call at the start of an HTTP handler to associate it with a task
        that was started in a previous request. The task must have been
        started **on this client, in this process**, and not yet ended: this
        selects an open task for the current context, it does not take over a
        task another client or process opened. 1.0 has no way to continue a
        task elsewhere.

        Args:
            task_id: A task_id from a prior ``start_task()`` call on this client.

        Raises:
            KyvvuValidationError: If *task_id* is outside the ``task_id`` grammar.
            KyvvuConfigError: If task_id is not open on this client.
        """
        self._check_task_id(task_id)
        if not self._is_open(task_id):
            raise KyvvuConfigError(
                f"task {task_id!r} is not active: it has ended or expired, or was never started here"
            )
        _current_task_id.set(task_id)

    def pause_task(self, key: str, task_id: str) -> None:
        """Leave *task_id* open while its run waits, and remember it under *key*.

        A framework integration calls this when a run pauses for an answer and a
        later run continues it, so that the later run writes into the same task
        and the policies still see the earlier steps. *key* names the paused
        conversation, for example a LangGraph ``thread_id``. The task is no
        longer the current one in this context. The link lasts until
        :meth:`take_paused_task` returns it, or until the task closes or expires.

        Raises:
            KyvvuConfigError: If *task_id* is not open on this client.
        """
        self.require_open_task(task_id)
        with self._task_lock:
            self._paused_tasks[key] = task_id
        if _current_task_id.get() == task_id:
            _current_task_id.set(None)

    def take_paused_task(self, key: str) -> Optional[str]:
        """Return the task that paused under *key* and forget the link.

        Returns ``None`` when no task paused under *key* on this client, or when
        that task has closed or expired since. Select the returned task with
        :meth:`resume_task`.
        """
        with self._task_lock:
            task_id = self._paused_tasks.pop(key, None)
        return task_id if task_id is not None and self._is_open(task_id) else None

    def _release_task(self, task_id: str) -> None:
        """Forget a closed task on the instance and in this context.

        The context is only cleared when *task_id* is the one current here, so
        closing task B from a context that is working on task A leaves A alone.
        """
        self._forget_task(task_id)
        if _current_task_id.get() == task_id:
            _current_task_id.set(None)

    def end_task(
        self,
        task_id: Optional[str] = None,
        *,
        context: Optional[Dict[str, Any]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        _template: Optional[BehaviorTemplate] = None,
    ) -> None:
        """End a task and flush its remaining buffered steps to the Kyvvu API.

        Steps are delivered at the latest by ``end_task()``; a task may be
        delivered in several batches, so some may have been sent before it.

        Args:
            task_id: Task identifier. Resolved via :meth:`current_task_id`
                if omitted.
            context: Event context dict for template matching.
            properties: Caller overrides merged on top of template defaults.
            meta: Engine-reserved multi-agent correlation fields.
            _template: Internal. A framework integration passes its own
                template so that it, not this client's decorator template,
                builds the task boundaries the integration opens.

        Raises:
            KyvvuConfigError: If no task is active and no task_id supplied, or
                the task is not open in this client (already ended, or started
                elsewhere).
        """
        tid = task_id if task_id is not None else self.current_task_id
        if tid is None:
            raise KyvvuConfigError("no active task to end; call kv.resume_task(task_id) or pass task_id=")
        self._check_task_id(tid)
        self.require_open_task(tid)

        agent_id = self.agent_id or ""
        behavior = self._build_task_behavior(
            ActionKind.task_end,
            agent_id,
            tid,
            context=context,
            properties=properties,
            meta=meta,
            template=_template,
        )
        self._close_task(behavior)

    def idle_task(
        self,
        task_id: Optional[str] = None,
        *,
        context: Optional[Dict[str, Any]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        _template: Optional[BehaviorTemplate] = None,
    ) -> None:
        """Mark a task as paused, e.g. while awaiting input.

        The task stays **open**: memory is assumed to persist across the idle
        period, so this records a ``task.idle`` marker without ending the task,
        discarding it from ``_active_tasks``, or clearing the active-task
        context. There is no explicit resume marker — the next action on the
        task signals resumption (AAG ``docs/model.md`` §2.1).

        Args:
            task_id: Task identifier. Resolved via :meth:`current_task_id`
                if omitted.
            context: Event context dict for template matching.
            properties: Caller overrides merged on top of template defaults.
            meta: Engine-reserved multi-agent correlation fields.
            _template: Internal. A framework integration passes its own
                template so that it, not this client's decorator template,
                builds the task boundaries the integration opens.

        Raises:
            KyvvuConfigError: If no task is active and no task_id supplied, or
                the task is not open in this client.
            KyvvuBlockedError: If a policy blocks the idle marker.
        """
        tid = task_id if task_id is not None else self.current_task_id
        if tid is None:
            raise KyvvuConfigError("no active task to idle; call kv.resume_task(task_id) or pass task_id=")
        self._check_task_id(tid)
        self.require_open_task(tid)

        agent_id = self.agent_id or ""
        behavior = self._build_task_behavior(
            ActionKind.task_idle,
            agent_id,
            tid,
            context=context,
            properties=properties,
            meta=meta,
            template=_template,
        )
        eval_ctx = self.make_eval_context(agent_id, tid)
        self.runner.evaluate(behavior, eval_ctx)
        self.runner.record(behavior)

    def error_task(
        self,
        task_id: Optional[str] = None,
        error: Optional[Exception] = None,
        *,
        context: Optional[Dict[str, Any]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        _template: Optional[BehaviorTemplate] = None,
    ) -> None:
        """End a task with an error and flush its remaining buffered steps.

        As with :meth:`end_task`, steps are delivered at the latest here; a
        task may be delivered in several batches.

        Args:
            task_id: Task identifier. Resolved via :meth:`current_task_id`
                if omitted.
            error: Optional exception to record in the Behavior properties.
            context: Event context dict for template matching.
            properties: Caller overrides merged on top of template defaults.
            meta: Engine-reserved multi-agent correlation fields.
            _template: Internal. A framework integration passes its own
                template so that it, not this client's decorator template,
                builds the task boundaries the integration opens.

        Raises:
            KyvvuConfigError: If no task is active and no task_id supplied, or
                the task is not open in this client (already closed, or
                started elsewhere).
        """
        tid = task_id if task_id is not None else self.current_task_id
        if tid is None:
            raise KyvvuConfigError("no active task to end with error; call kv.resume_task(task_id) or pass task_id=")
        self._check_task_id(tid)
        self.require_open_task(tid)

        agent_id = self.agent_id or ""

        # Merge error info into properties
        error_props: Dict[str, Any] = {}
        if error is not None:
            error_props["error"] = to_ijson_capture(str(error))
            error_props["error_type"] = type(error).__name__
        merged_props = deep_merge(error_props, properties or {}) if properties else error_props

        behavior = self._build_task_behavior(
            ActionKind.task_error,
            agent_id,
            tid,
            context=context,
            properties=merged_props,
            meta=meta,
            template=_template,
        )
        self._close_task(
            behavior,
            recorded_properties=_marker_props(behavior.properties, error=error),
        )

    def _retain_block(self, task_id: str, exc: KyvvuBlockedError) -> None:
        """Keep the first hard denial of a task that is still open."""
        with self._task_lock:
            if self._is_open(task_id):
                self._hard_blocks.setdefault(task_id, exc)

    def deny_unverifiable_input(self, behavior: Behavior, reason: str) -> NoReturn:
        """Record and retain a hard denial when full-input evaluation is impossible."""
        from kyvvu_engine import Action, PolicyResult

        result = EvalResult(action=Action.block, risk_score=1.0,
                            action_id=behavior.action_id or str(uuid4()), policies=[PolicyResult(
            policy_id=None, name="full input required", severity="critical", violated=True,
            violation_details={"reason": reason},
        )])
        exc = KyvvuBlockedError(result, step_name=behavior.step_name)
        self._retain_block(behavior.task_id, exc)
        recorded = self.runner.record(behavior.model_copy(update={
            "action_id": result.action_id, "output": {"status": "blocked", "error": reason},
        }))
        exc.result = result.model_copy(update={"recorded_seq": recorded.seq})
        raise exc

    def require_full_input(self, behavior: Behavior) -> None:
        """Never pass an incomplete captured payload to policy evaluation."""
        from kyvvu_templates.limits import MappingError, require_policy_payload

        try:
            require_policy_payload(behavior.input, behavior.properties)
        except MappingError as exc:
            self.deny_unverifiable_input(behavior, str(exc))

    def preview_step(self, intended: Behavior, context: EvalContext) -> EvalResult:
        """Check capture before validation without staging a second action.

        The actual dispatch is evaluated and staged by the runner after host
        validation. Refusals still use the runner's normal denial path.
        """
        self.require_full_input(intended)
        status = self.runner.ensure_policies()
        reused = str(intended.properties.get("call_id")) in self._call_ids.get(intended.task_id, ())
        if reused or status.registration_blocked or (
            status.load_state is PolicyLoadState.unavailable and self._settings.fail_mode == "closed"
        ):
            return self.evaluate_step(intended, context)
        result = self.runner._engine.evaluate(intended, context)
        if result.action.value == "block":
            return self.evaluate_step(intended, context)
        return result.model_copy(update={"action_id": intended.action_id or str(uuid4())})

    def peek_step(self, intended: Behavior, context: EvalContext) -> EvalResult:
        """Return what the policies decide about *intended*, and record nothing.

        A host uses the answer to choose what to do first, such as asking a person for an
        approval. It permits nothing: the step still has to pass :meth:`preview_step` or
        :meth:`evaluate_step` before it runs.
        """
        self.runner.ensure_policies()
        return self.runner._engine.evaluate(intended, context)

    def evaluate_step(self, behavior: Behavior, context: EvalContext) -> EvalResult:
        """Keep a hard denial until the task closes, even if its caller catches it."""
        from kyvvu_engine.harness_decision import harness_decision

        from kyvvu_engine import Action, PolicyResult

        properties = dict(behavior.properties)
        properties.setdefault("call_id", str(uuid4()))
        behavior.properties = properties
        self.require_full_input(behavior)
        call_id = str(properties["call_id"])
        with self._task_lock:
            self.require_open_task(behavior.task_id)
            used = self._call_ids.setdefault(behavior.task_id, set())
            reused = call_id in used
            used.add(call_id)
        if reused:
            action_id = behavior.action_id or str(uuid4())
            result = EvalResult(action=Action.block, risk_score=1.0, action_id=action_id, policies=[PolicyResult(
                policy_id=None, name="call_id reuse refused", severity="critical", violated=True,
                violation_details={"reason": f"call_id {call_id!r} cannot be reused within a task"},
            )])
            exc = KyvvuBlockedError(result, step_name=behavior.step_name)
            self._retain_block(behavior.task_id, exc)
            recorded = self.runner.record(behavior.model_copy(update={
                "action_id": action_id, "output": {"status": "blocked", "error": str(exc)},
            }))
            exc.result = result.model_copy(update={"recorded_seq": recorded.seq})
            raise exc
        try:
            return self.runner.evaluate(behavior, context)
        except KyvvuBlockedError as exc:
            if harness_decision(exc.result.action, exc.result.policies, can_show_warning=True) != "ask":
                self._retain_block(behavior.task_id, exc)
            raise

    def refuse_call_id(self, behavior: Behavior) -> None:
        """Refuse any later call in this task that repeats the call id of *behavior*."""
        with self._task_lock:
            if self._is_open(behavior.task_id):
                self._call_ids.setdefault(behavior.task_id, set()).add(str(behavior.properties["call_id"]))

    def _close_task(
        self,
        behavior: Behavior,
        *,
        recorded_properties: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Evaluate, record and flush a closing boundary (``task.end``/``task.error``).

        Open intents are settled as abandoned before the boundary is recorded,
        so the boundary is the task's last recorded step. Shared by :meth:`end_task`,
        :meth:`error_task` and :meth:`add_step`, so a closing boundary has one
        shape and one order whichever API emits it.
        """
        tid = behavior.task_id
        blocked = self._hard_blocks.get(tid)
        if behavior.kind is ActionKind.task_end and blocked is not None:
            self.flush_task_error(tid, blocked)
            raise blocked
        self.runner.evaluate(behavior, self.make_eval_context(behavior.agent_id, tid))
        # After the evaluation, so a blocked boundary leaves the task as it was.
        self.runner.abandon_open_intents(tid)
        self.abandon_pending_gates(tid)
        if recorded_properties is not None:
            behavior = behavior.model_copy(update={"properties": recorded_properties})
        self.runner.record(behavior)
        try:
            self._end_in_engine(tid)
        finally:
            self._release_task(tid)

    def _end_in_engine(self, task_id: str) -> None:
        """End the task in the engine; it stays open here until the caller releases it."""
        with self._task_lock:
            self._started_tasks.pop(task_id, None)
        self.runner.end_task(task_id)

    def flush_task_error(self, task_id: str, exc: BaseException) -> None:
        """Close a task as errored without re-evaluating, exactly once.

        Records a ``task.error`` Behavior directly and ends the task. Unlike
        :meth:`error_task`, this does **not** run the policy engine on the
        error Behavior.

        **A policy block does not call this.** The engine records a blocked
        step itself and raises, leaving the task open, so that path history
        (taint, gates, sequences) survives and the caller can approve and
        retry. This remains for a caller that has decided to abandon a task
        without a policy pass.

        The ``task.error`` is built by the same template path as
        :meth:`error_task`, so both close a task in one shape. A client built
        with ``template=None`` has no boundary rules; it records a plain
        ``task.error`` instead.

        Idempotent: a task that is not active is left alone, so a second call
        records nothing and flushes nothing.

        Args:
            task_id: The task to flush. No-op if falsy or not active.
            exc: The exception that caused the flush.
        """
        if not task_id or not self._is_open(task_id):
            return
        agent_id = self.agent_id or ""
        try:
            error_behavior: Behavior
            if self._template is not None:
                error_behavior = self._build_task_behavior(
                    ActionKind.task_error, agent_id, task_id,
                )
                error_behavior = error_behavior.model_copy(update={
                    "properties": _marker_props(error_behavior.properties, error=exc),
                })
            else:
                error_behavior = Behavior(
                    agent_id=agent_id,
                    task_id=task_id,
                    kind=ActionKind.task_error,
                    verb=None,
                    step_name="blocked",
                    properties=_marker_props(None, error=exc),
                )
            self.abandon_pending_gates(task_id)
            self.runner.record(error_behavior)
            self._end_in_engine(task_id)
        except Exception:
            logger.warning("Failed to flush task after block: %s", task_id, exc_info=True)
        finally:
            self._release_task(task_id)

    # ------------------------------------------------------------------
    # Ad-hoc step recording
    # ------------------------------------------------------------------

    def start_gate(
        self, name: str, *, properties: Optional[Dict[str, Any]] = None, request: Optional[str] = None,
    ) -> Behavior:
        """Evaluate a pending human gate before the host interrupts for an answer.

        With *request*, the waiting gate can be found again with :meth:`waiting_gate`, also by
        another adapter object of the same client. It names the question, not the decision.
        """
        task_id = self.current_task_id
        if task_id is None:
            raise KyvvuConfigError("Native approval requires an active task")
        self.require_open_task(task_id)
        from kyvvu.templates import load

        mapped = load("decorator").match({"event": "native_gate", "name": name})
        if mapped is None:
            raise KyvvuConfigError("The decorator template must map native_gate")
        intended = Behavior(**{
            **mapped, "agent_id": self.agent_id or "", "task_id": task_id, "action_id": str(uuid4()),
            "properties": {**mapped.get("properties", {}), **(properties or {}), "kind": "human"},
        })
        intended.properties.setdefault("call_id", intended.action_id)
        result = self.evaluate_pending_gate(intended, self.make_eval_context(intended.agent_id, task_id))
        if request is not None and result.action_id is not None:
            with self._task_lock:
                self._gate_requests.setdefault(task_id, {})[request] = result.action_id
        return intended.model_copy(update={"action_id": result.action_id})

    def waiting_gate(self, request: str, task_id: Optional[str] = None) -> Optional[Behavior]:
        """Return the gate that waits for the answer to *request* in the task, or ``None``.

        The gate stops waiting when :meth:`finish_gate` settles it or the task closes.
        """
        task_id = task_id or self.current_task_id
        with self._task_lock:
            action_id = self._gate_requests.get(task_id or "", {}).get(request)
            return self._pending_gate_intents.get(task_id or "", {}).get(action_id or "")

    def evaluate_pending_gate(self, intended: Behavior, context: EvalContext) -> EvalResult:
        """Check a question without putting an unanswered intent in rule history."""
        result = self.preview_step(intended, context)
        action_id = result.action_id or str(uuid4())
        with self._task_lock:
            self.require_open_task(intended.task_id)
            self._pending_gate_intents.setdefault(intended.task_id, {})[action_id] = intended.model_copy(
                update={"action_id": action_id},
            )
        return result.model_copy(update={"action_id": action_id})

    def abandon_pending_gates(self, task_id: str) -> None:
        """Export unanswered questions only after the task's last evaluation."""
        self._gate_requests.pop(task_id, None)
        for intended in self._pending_gate_intents.pop(task_id, {}).values():
            self.runner.record(intended.model_copy(update={"output": {"status": "abandoned"}}))

    def finish_gate(self, intended: Behavior, approved: bool) -> None:
        """Settle a pending gate from an explicit host answer."""
        if type(approved) is not bool:
            raise ValueError("Native approval requires a boolean resume answer")
        output = {"decision": "pass" if approved else "deny"}
        with self._task_lock:
            self._pending_gate_intents.get(intended.task_id, {}).pop(intended.action_id or "", None)
            requests = self._gate_requests.get(intended.task_id, {})
            for request in [request for request, waiting in requests.items() if waiting == intended.action_id]:
                del requests[request]
        if self.runner.is_task_open(intended.task_id):
            self.runner.record(intended.model_copy(update={"output": output}))
        else:
            # A resumed invoke may own a new root task after suspension ended.
            self.add_step(intended.kind, intended.step_name, properties=intended.properties, output=output)

    def add_step(
        self,
        kind: Optional[Union[str, ActionKind]] = None,
        step_name: Optional[str] = None,
        *,
        input: Optional[Dict[str, Any]] = None,
        output: Optional[Dict[str, Any]] = None,
        verb: Optional[Union[str, Verb]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        task_id: Optional[str] = None,
        action_id: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        """Record an ad-hoc compliance step without wrapping a function.

        Use this when the ``@kv.step`` decorator is not practical — for
        example when instrumenting third-party code, dynamically chosen
        tools, or inline sequences where a dedicated function would be
        boilerplate.  The caller supplies all fields explicitly; no
        template matching is performed.

        Args:
            kind: Step type enum value or its string representation
                (e.g. ``ActionKind.step_model`` or ``"step.model"``).
            step_name: Human-readable name for this step: 1-255 characters,
                no control characters.  Defaults to the ``kind`` value string
                if omitted.
            input: Input data dict to record. Coerced to I-JSON as described
                in :func:`kyvvu_engine.to_ijson_capture` (a datetime becomes an ISO string, a
                tuple a list, NaN the string ``"NaN"``, ...).
            output: Output data dict to record, coerced the same way.
            verb: HTTP-style verb (e.g. ``Verb.POST`` or ``"POST"``).
            properties: Arbitrary key-value metadata for the step.
            meta: Engine-reserved multi-agent correlation fields.
            task_id: Explicit task identifier (letters, digits and
                ``. _ : -``, 1-100 characters).  When omitted, the active
                task from :meth:`start_task` is used. The task must be open in
                this client: a step into a task that has ended, or that another
                process started, is refused.
            action_id: Optional caller identifier for this action (letters,
                digits and ``. _ : -``, 1-255 characters). Generated
                by the runner when omitted. **Unique per (agent_id, task_id)**,
                except to pair an intended step with its own completion; a
                duplicate is refused with ``ValueError``.
            **kwargs: Additional fields validated by the step builder.

        A task boundary kind is accepted, built and handled exactly as the
        matching method builds and handles it: ``task.start`` opens the task
        in this client (without selecting it in this context, so pass
        ``task_id=`` afterwards), and ``task.end`` / ``task.error`` settle
        open intents, record the boundary last, and close and flush the task.
        A boundary carries no ``input``, ``output``, ``verb`` or
        ``action_id``. Prefer :meth:`start_task`, :meth:`end_task` and
        :meth:`error_task`.

        Raises:
            KyvvuConfigError: If ``agent_id`` is not set, no active task
                can be resolved, the task is not open in this client, or a
                ``task.start`` names a task that is already open or has ended.
            KyvvuValidationError: If ``kind`` or ``verb`` is an unknown
                string value (lists the valid values), or ``properties`` /
                ``meta`` hold a value that is not I-JSON (names its path;
                these are not coerced, because policies read them), or a task
                boundary is given ``input``, ``output``, ``verb`` or
                ``action_id``, or ``task_id``, ``action_id`` or ``step_name``
                is outside its grammar (see :class:`~kyvvu_engine.Behavior`;
                they are refused, not mapped).
            ValueError: If ``action_id`` is already used in the task, or
                ``meta`` carries a reserved ``kyvvu.`` key.
            KyvvuBlockedError: If the step is blocked by a policy rule.
        """
        if "step_type" in kwargs:
            raise TypeError("step_type was renamed to kind; use kind.")
        if kwargs:
            raise TypeError(f"Unexpected step argument: {next(iter(kwargs))}")
        if kind is None:
            raise TypeError("Missing required step argument: kind")

        agent_id = self.agent_id
        if agent_id is None:
            raise KyvvuConfigError("no agent_id — either pass agent_id to Kyvvu() or call register_agent()")

        tid = task_id if task_id is not None else self.current_task_id
        if tid is None:
            raise KyvvuConfigError("no active task; call kv.resume_task(task_id) or pass task_id=")
        self._check_task_id(tid)
        try:
            if action_id is not None:
                check_action_id(action_id)
            if step_name is not None:
                check_step_name(step_name)
        except ValueError as exc:
            raise KyvvuValidationError(str(exc)) from None

        if isinstance(kind, str):
            try:
                _kind = ActionKind(kind)
            except ValueError:
                raise KyvvuValidationError(
                    f"Invalid kind: '{kind}'. "
                    f"Must be one of: {', '.join(e.value for e in ActionKind)}"
                )
        else:
            _kind = kind

        _verb: Optional[Verb]
        if isinstance(verb, str):
            try:
                _verb = Verb(verb)
            except ValueError:
                raise KyvvuValidationError(
                    f"Invalid verb: '{verb}'. "
                    f"Must be one of: {', '.join(e.value for e in Verb)}"
                )
        else:
            _verb = verb

        if _kind is ActionKind.task_start:
            if self._is_open(tid):
                raise KyvvuConfigError(
                    f"task {tid!r} is already open in this client; a task is "
                    f"started once. Start a task with a new task_id."
                )
            self._refuse_closed_task(tid)
        else:
            self.require_open_task(tid)

        if _kind in TASK_BOUNDARY_KINDS:
            self._add_boundary(
                _kind, agent_id, tid,
                step_name=step_name, verb=_verb, input=input, output=output,
                properties=properties, meta=meta, action_id=action_id,
            )
            return

        resolved_properties = dict(properties or {})
        if _kind is ActionKind.step_gate:
            if "guard" in resolved_properties:
                raise ValueError("step.gate uses properties.kind and output.decision, not properties.guard")
            resolved_properties.setdefault("kind", "human")
            if resolved_properties["kind"] not in {"human", "guardrail"}:
                raise ValueError("step.gate properties.kind must be human or guardrail")
            if output is not None and output.get("decision") not in {"pass", "deny"}:
                raise ValueError("completed step.gate output.decision must be pass or deny")

        # input/output are captured data: coerce, never fail the caller over
        # an unrepresentable value. properties/meta are what policies read, so
        # they stay strict and a non-I-JSON value is refused by path.
        input = capture_dict(input)
        output = capture_dict(output)
        try:
            behavior = Behavior(
                agent_id=agent_id,
                task_id=tid,
                action_id=action_id,
                kind=_kind,
                verb=_verb,
                step_name=step_name or _kind.value,
                input=input,
                output=output,
                properties=resolved_properties,
                meta=meta,
            )
        except ValidationError as exc:
            raise KyvvuValidationError(
                "add_step: invalid step: "
                + "; ".join(str(err.get("msg", "")).removeprefix("Value error, ") for err in exc.errors())
            ) from exc

        eval_ctx = self.make_eval_context(agent_id, tid)

        # A block raises KyvvuBlockedError to the caller; the engine has
        # already recorded the blocked step, with its evaluation.
        eval_result = self.evaluate_step(behavior, eval_ctx)

        completed_output = output if output is not None else {"status": "success"}
        if output is None and _kind is ActionKind.step_gate:
            completed_output["decision"] = "deny"
        self.runner.record(behavior.model_copy(update={
            "action_id": eval_result.action_id, "output": completed_output,
        }))

    def _add_boundary(
        self,
        kind: ActionKind,
        agent_id: str,
        tid: str,
        *,
        step_name: Optional[str],
        verb: Optional[Verb],
        input: Optional[Dict[str, Any]],
        output: Optional[Dict[str, Any]],
        properties: Optional[Dict[str, Any]],
        meta: Optional[Dict[str, Any]],
        action_id: Optional[str],
    ) -> None:
        """Write a task boundary from :meth:`add_step` through the lifecycle path.

        Built by :meth:`_finish_task_behavior` and handled exactly as the
        matching lifecycle method handles it: ``task.start`` opens the task
        (without selecting it in this context), ``task.end``/``task.error``
        settle open intents, record the boundary last and close the task, and
        ``task.idle`` is evaluated and recorded. A block is handled as those
        methods handle it; a boundary never gets an ``output``.
        """
        extra = [
            name for name, value in (
                ("input", input), ("output", output), ("verb", verb), ("action_id", action_id),
            ) if value is not None
        ]
        if extra:
            raise KyvvuValidationError(
                f"{kind.value} is a task boundary; it carries no {', '.join(extra)}"
            )
        try:
            behavior = self._finish_task_behavior(
                kind, agent_id, tid,
                properties=dict(properties or {}),
                step_name=step_name or kind.value,
                meta=meta,
            )
        except ValidationError as exc:
            raise KyvvuValidationError(
                "add_step: invalid step: "
                + "; ".join(str(err.get("msg", "")).removeprefix("Value error, ") for err in exc.errors())
            ) from exc

        if kind is ActionKind.task_start:
            self._active_tasks.add(tid)
            self._open_task(
                behavior,
                blocked_error=lambda exc: self._finish_task_behavior(
                    ActionKind.task_error, agent_id, tid,
                    properties=_marker_props(None, error=exc, error_type="blocked"),
                    step_name=ActionKind.task_error.value,
                ),
                on_failure=lambda: None,
            )
        elif kind in (ActionKind.task_end, ActionKind.task_error):
            self._close_task(behavior)
        else:
            self.runner.evaluate(behavior, self.make_eval_context(agent_id, tid))
            self.runner.record(behavior)

    # ------------------------------------------------------------------
    # Internal: template-driven Behavior construction for task lifecycle
    # ------------------------------------------------------------------

    def _build_task_behavior(
        self,
        kind: ActionKind,
        agent_id: str,
        task_id: str,
        *,
        context: Optional[Dict[str, Any]] = None,
        properties: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        template: Optional[BehaviorTemplate] = None,
        framework: Optional[str] = None,
    ) -> Behavior:
        """Build a task-lifecycle Behavior via the template system.

        Args:
            kind: One of the four members of
                :data:`~kyvvu_engine.schemas.TASK_BOUNDARY_KINDS`.
            agent_id: Agent identifier.
            task_id: Task identifier.
            context: Event context for template matching.
            properties: Caller overrides merged on top of template defaults.
            meta: Engine-reserved multi-agent correlation fields.
            template: The integration's template when a framework adapter is
                opening the boundary; otherwise this client's own.
            framework: Framework name attached to the task boundary.

        Returns:
            Constructed Behavior with template-matched fields.

        Raises:
            KyvvuConfigError: If the template has no rule matching ``kind``.
                This used to fall back to a synthesized dict, which silently
                cost the caller the template's property extraction and changed
                the resolved ``step_name`` — a template that omits a boundary
                type is a bug in the template, not a degraded mode.
        """
        # Build event context for template matching
        event_ctx: Dict[str, Any] = {"kind": kind.value}
        if context:
            event_ctx.update(context)

        # Template match. A boundary type the template does not cover is a
        # template bug: fail here, where the offending kind is still in
        # hand, rather than emitting a behavior with the wrong step_name and no
        # extracted properties.
        active = template if template is not None else self._template
        if active is None:
            raise KyvvuConfigError(
                f"cannot record {kind.value!r}: this client was built with "
                f"template=None, which has no rules to build task boundaries "
                f"from. Use a framework integration (it brings its own "
                f"template), or build the client with the default template or "
                f"a BehaviorTemplate of your own."
            )
        matched = active.match(event_ctx)
        if not matched:
            raise KyvvuConfigError(
                f"template {active.name!r} has no rule matching "
                f"kind={kind.value!r}. Every task-boundary type must "
                f"be covered: "
                f"{', '.join(sorted(s.value for s in TASK_BOUNDARY_KINDS))}."
            )

        # A template extracts properties from the framework's event context,
        # so they are captured values: coerce them to I-JSON. Caller overrides
        # merged below are explicit and stay strict.
        matched = dict(matched)
        if "properties" in matched:
            matched["properties"] = to_ijson_capture(matched["properties"] or {})

        # Deep-merge caller overrides on top of template defaults
        overrides: Dict[str, Any] = {}
        if properties is not None:
            overrides["properties"] = properties
        merged = deep_merge(matched, overrides) if overrides else matched
        raw_verb = merged.get("verb")
        return self._finish_task_behavior(
            kind,
            agent_id,
            task_id,
            properties=dict(merged.get("properties") or {}),
            # Rendered from a function, chain or crew name: normalised, never refused.
            step_name=capture_step_name(merged.get("step_name") or "", fallback=kind.value),
            verb=Verb(raw_verb) if raw_verb else None,
            meta=meta,
            framework=framework,
        )

    def _finish_task_behavior(
        self,
        kind: ActionKind,
        agent_id: str,
        task_id: str,
        *,
        properties: Dict[str, Any],
        step_name: str,
        verb: Optional[Verb] = None,
        meta: Optional[Dict[str, Any]] = None,
        framework: Optional[str] = None,
    ) -> Behavior:
        """Build a task boundary from resolved fields: the one boundary shape.

        :meth:`_build_task_behavior` calls this after template matching, and
        :meth:`add_step` calls it directly (it does no template matching), so
        a boundary carries the same fields whichever API emits it: no
        ``input``/``output``, ``properties.task`` without ``status``/``name``/
        ``description``, and on ``task.start`` the agent context and
        ``aag_version``.
        """
        resolved_properties = dict(properties)
        task_props = resolved_properties.get("task")
        if isinstance(task_props, dict):
            task_props = {key: value for key, value in task_props.items()
                          if key not in {"status", "name", "description"}}
            if task_props:
                resolved_properties["task"] = task_props
            else:
                resolved_properties.pop("task")
        if kind is ActionKind.task_start:
            resolved_properties["agent"] = self._agent_context(framework)

        return Behavior(
            agent_id=agent_id,
            task_id=task_id,
            kind=kind,
            aag_version=AAG_TASK_START_VERSION if kind == ActionKind.task_start else None,
            verb=verb,
            step_name=step_name,
            properties=resolved_properties,
            meta=meta,
        )

    # ------------------------------------------------------------------
    # Legacy aliases (Phase 3 transition)
    # ------------------------------------------------------------------

    def begin_task(self, task_id: Optional[str] = None) -> str:
        """Alias for :meth:`start_task` (backward compatibility).

        Args:
            task_id: Optional task identifier.

        Returns:
            The active task_id.
        """
        return self.start_task(task_id)
