# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The one client the Claude hooks use to talk to their session's ``kyvvu-serve``.

One ``kyvvu-serve`` process owns the long-lived engine runner for a Claude
session, and the hooks are short-lived AAG emitters: each maps its hook event
to a :class:`~kyvvu_engine.Behavior` client-side and calls ``POST /evaluate``,
``/record`` and ``/end_task`` on that server over a mode-0600 Unix socket with
a per-install token. This module is the only way they make those calls.

Hook path constraints, decided with the split:

- **Cheap to import.** Every hook invocation is a fresh process, so the
  module is stdlib-only HTTP/1.1 over AF_UNIX. It must never import httpx or
  FastAPI; the engine is touched only under ``TYPE_CHECKING`` so that even
  the package import stays light.
- **Parsed once, here.** Responses are pydantic models on the wire and are
  read exactly once at this boundary into frozen dataclasses
  (:class:`EvaluateResult`, :class:`RecordResult`); a health answer is the
  engine's :class:`~kyvvu_engine.PolicyStatus` itself.
- **Failures are typed, not mapped.** The client distinguishes *no connection*
  (:class:`ServeUnreachable`: socket missing, connection refused, connect timeout)
  from *an answer that refused* (:class:`ServeRejected`: 4xx such as a 409
  task-state conflict or a 422 validation error) from *a server fault*
  (:class:`ServeFailed`: 5xx, malformed answer, or failure after connecting). Mapping an unreachable server to the
  configured ``fail_mode`` is the caller's decision, not the client's.
"""

from __future__ import annotations

import http.client
import json
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypeAlias, Literal

if TYPE_CHECKING:
    # Types only: importing kyvvu_engine here would price it into every hook
    # invocation, which this module exists to keep cheap.
    from collections.abc import Mapping

    from kyvvu_engine import Behavior, EvalContext, PolicyStatus

__all__ = [
    "DEFAULT_TIMEOUT",
    "EvaluateResult",
    "RecordResult",
    "ServeClient",
    "ServeError",
    "ServeFailed",
    "ServeRejected",
    "ServeUnreachable",
]

#: The default per-call timeout, in seconds. A hook call is on the user's
#: critical path, so an unanswered one must surface while the tool call is
#: still waiting, not after the session has moved on.
DEFAULT_TIMEOUT = 2.0


class ServeError(RuntimeError):
    """Base class for every failure of a call to ``kyvvu-serve``."""


class ServeUnreachable(ServeError):
    """Could not connect: socket missing, connection refused, connect timeout.

    The caller maps this to the configured ``fail_mode``; the client only
    names it. A missing socket means the session's server was never started
    or has already stopped; a refused one usually means it died mid-session.
    Only SessionStart may start a serve, after lifecycle eligibility checks.
    """


class ServeRejected(ServeError):
    """The server answered a 4xx, refusing the request as made.

    Attributes:
        status: The HTTP status (401 bad token, 409 task-state conflict,
            422 validation).
        detail: The server's ``detail``, when it sent one.
    """

    def __init__(self, status: int, detail: str = "") -> None:
        self.status = status
        self.detail = detail
        message = f"kyvvu-serve refused the request with HTTP {status}"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


class ServeFailed(ServeError):
    """Connected, but received a 5xx, an unreadable answer or no answer.

    Unlike a rejection, retrying says nothing about whether the first attempt
    took effect, so the exception carries the answer the caller would need to
    decide.

    Attributes:
        status: The HTTP status, or ``None`` when the failure was a success
            body the client could not parse.
        detail: What the server answered, when it said anything.
    """

    def __init__(self, status: int | None, detail: str = "") -> None:
        self.status = status
        self.detail = detail
        where = f"HTTP {status}" if status is not None else "an unreadable answer"
        message = f"kyvvu-serve failed the request with {where}"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


@dataclass(frozen=True)
class EvaluateResult:
    """The parsed answer of ``POST /evaluate``: the verdict on an intended step.

    ``policies`` holds the policy verdicts that judged the step, as the
    server serialized them. ``recorded_seq`` is set when ``/evaluate`` itself
    recorded the step: a blocked ``step.*`` behaviour is recorded by the
    evaluation, and the caller must not ``/record`` that ``action_id`` again.
    """

    action: str
    risk_score: float
    policies: tuple[dict[str, Any], ...] = ()
    action_id: str | None = None
    blocked: bool = False
    recorded_seq: int | None = None


@dataclass(frozen=True)
class RecordResult:
    """The parsed answer of ``POST /record``: where the step landed in history."""

    seq: int
    task_id: str


#: Behaviours arrive from the mapper as :class:`~kyvvu_engine.Behavior`
#: objects and in tests as plain mappings; both are one JSON body.
_BehaviorLike: TypeAlias = "Behavior | Mapping[str, Any]"
_ContextLike: TypeAlias = "EvalContext | Mapping[str, Any]"


class ServeClient:
    """One session's handle on its ``kyvvu-serve`` Unix socket.

    Holds no connection: a hook process makes a handful of calls and exits,
    so each call opens its own short-lived socket (``Connection: close``)
    rather than pooling anything across a process that will not be there.

    The bearer token is read from the session's token file on **each call**:
    the file is per-install, mode 0600, and reading it at call time means a
    rotated token takes effect without rebuilding the client, and a hook that
    never calls never reads it.
    """

    def __init__(self, socket_path: Path, token_file: Path) -> None:
        """Address the server on *socket_path*, authenticated by *token_file*."""
        self._socket_path = Path(socket_path)
        self._token_file = Path(token_file)
        # Observed by the hook's total deadline when an RPC is still waiting.
        self.connected = False

    def hook(self, event: dict[str, Any], *, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
        """Forward an unchanged agent event to the integration's sidecar handler."""
        return self._call("POST", "/hook", event, timeout)

    def health(self, *, timeout: float = DEFAULT_TIMEOUT) -> PolicyStatus:
        """Return the server's policy status: liveness plus what it enforces."""
        payload = self._call("GET", "/health", None, timeout)
        from kyvvu_engine import PolicyStatus

        return PolicyStatus.model_validate(payload)

    def evaluate(
        self,
        behavior: _BehaviorLike,
        context: _ContextLike,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> EvaluateResult:
        """Preflight an intended step; the engine records it itself if blocked."""
        payload = self._call(
            "POST",
            "/evaluate",
            {"intended": _jsonable(behavior), "context": _jsonable(context)},
            timeout,
        )
        policies = payload.get("policies")
        if not isinstance(policies, list):
            raise ServeFailed(None, f"/evaluate answered without a policies list: {payload!r}")
        return EvaluateResult(
            action=_required_str(payload, "action", "/evaluate"),
            risk_score=_required_float(payload, "risk_score", "/evaluate"),
            policies=tuple(policies),
            action_id=_optional_str(payload, "action_id", "/evaluate"),
            blocked=bool(payload.get("blocked", False)),
            recorded_seq=_optional_int(payload, "recorded_seq", "/evaluate"),
        )

    def record(
        self,
        step: _BehaviorLike,
        context: _ContextLike | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> RecordResult:
        """Record a completed step; a ``task.start`` record opens the task."""
        body: dict[str, Any] = {"step": _jsonable(step)}
        if context is not None:
            body["context"] = _jsonable(context)
        payload = self._call("POST", "/record", body, timeout)
        return RecordResult(
            seq=_required_int(payload, "seq", "/record"),
            task_id=_required_str(payload, "task_id", "/record"),
        )

    def end_task(
        self,
        task_id: str,
        agent_id: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Close the session's task; an unopened one is a 409 ServeRejected."""
        self._call("POST", "/end_task", {"task_id": task_id, "agent_id": agent_id}, timeout)

    # -- the one request path ---------------------------------------------

    def _call(
        self,
        method: Literal["GET", "POST"],
        path: str,
        body: dict[str, Any] | None,
        timeout: float,
    ) -> dict[str, Any]:
        """Make one HTTP/1.1 request over the session socket and parse its answer.

        Every non-2xx answer is mapped to its typed error here, once, so the
        four public methods above carry no error handling of their own.
        """
        token = self._token_file.read_text(encoding="utf-8").strip()
        self.connected = False
        connection = _UnixHTTPConnection(self._socket_path, timeout)
        try:
            try:
                connection.connect()
            except OSError as exc:
                raise ServeUnreachable(f"kyvvu-serve at {self._socket_path} did not answer: {exc}") from exc
            self.connected = True
            connection.request(
                method,
                path,
                body=None if body is None else json.dumps(body),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "Connection": "close",
                },
            )
            response = connection.getresponse()
            raw = response.read()
            status = response.status
        except (OSError, http.client.HTTPException) as exc:
            raise ServeFailed(None, f"connected to {self._socket_path} but received no verdict: {exc}") from exc
        finally:
            connection.close()
        payload = _parse_body(raw, status)
        if 200 <= status < 300:
            return payload
        if 400 <= status < 500:
            raise ServeRejected(status, _detail(payload, raw))
        raise ServeFailed(status, _detail(payload, raw))


class _UnixHTTPConnection(http.client.HTTPConnection):
    """An ``HTTPConnection`` whose transport is the session's Unix socket.

    Reuses the stdlib's HTTP/1.1 framing -- request line, headers, Content-
    Length, chunked responses -- so the only code this module owns is the
    AF_UNIX connect and the response parsing above. ``host`` is a placeholder:
    the socket, not a DNS name, decides where the bytes go.
    """

    def __init__(self, socket_path: Path, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        """Open one AF_UNIX stream; a missing or dead socket raises OSError."""
        transport = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        transport.settimeout(self.timeout)
        try:
            transport.connect(str(self._socket_path))
        except OSError:
            transport.close()
            raise
        self.sock = transport


def _jsonable(value: Behavior | EvalContext | Mapping[str, Any]) -> dict[str, Any]:
    """Serialize a ``Behavior``, an ``EvalContext`` or an already-plain mapping to JSON data."""
    if isinstance(value, dict):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump(mode="json", exclude_none=True)
        if isinstance(dumped, dict):
            return dumped
    return dict(value)


def _parse_body(raw: bytes, status: int) -> dict[str, Any]:
    """Parse a response body as a JSON object; anything else is a server fault."""
    if not raw:
        raise ServeFailed(status, "the answer had no body")
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ServeFailed(status, f"the answer was not JSON: {raw[:200]!r}") from exc
    if not isinstance(parsed, dict):
        raise ServeFailed(status, f"the answer was not a JSON object: {parsed!r}")
    return parsed


def _detail(payload: dict[str, Any], raw: bytes) -> str:
    """Extract the server's ``detail`` for an error message."""
    detail = payload.get("detail")
    if isinstance(detail, str):
        return detail
    if detail is not None:
        return json.dumps(detail)
    return raw.decode("utf-8", errors="replace")[:200]


def _required(payload: dict[str, Any], key: str, endpoint: str) -> Any:
    """Read a field a success answer must carry, or call the answer a fault."""
    value = payload.get(key)
    if value is None:
        raise ServeFailed(None, f"{endpoint} answered 2xx without {key!r}: {payload!r}")
    return value


def _required_str(payload: dict[str, Any], key: str, endpoint: str) -> str:
    value = _required(payload, key, endpoint)
    if not isinstance(value, str):
        raise ServeFailed(None, f"{endpoint} answered a non-string {key!r}: {value!r}")
    return value


def _required_int(payload: dict[str, Any], key: str, endpoint: str) -> int:
    value = _required(payload, key, endpoint)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ServeFailed(None, f"{endpoint} answered a non-integer {key!r}: {value!r}")
    return value


def _required_float(payload: dict[str, Any], key: str, endpoint: str) -> float:
    value = _required(payload, key, endpoint)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ServeFailed(None, f"{endpoint} answered a non-numeric {key!r}: {value!r}")
    return float(value)


def _optional_str(payload: dict[str, Any], key: str, endpoint: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ServeFailed(None, f"{endpoint} answered a non-string {key!r}: {value!r}")
    return value


def _optional_int(payload: dict[str, Any], key: str, endpoint: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ServeFailed(None, f"{endpoint} answered a non-integer {key!r}: {value!r}")
    return value
