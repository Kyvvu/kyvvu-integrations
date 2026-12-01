"""A platform a test can silence and bring back, which checks what it is sent.

The sidecar's own schedule -- trace flushes and policy refreshes that no hook
waits for -- only shows against a platform whose reachability changes while the
sidecar runs, at one fixed URL. This one is always listening on the same port
and answers in one of three ways:

- ``answering``: policy fetches get the policy set the test chose, and trace
  batches are checked the way ``POST /api/v1/logs/batch`` checks them: a
  client-chained batch must continue the stored chain (``seq`` = tail + 1,
  contiguous) with every hash equal to the platform's own recomputation, an
  ``action_id`` already stored is refused (409), and a retry carrying an
  ``Idempotency-Key`` already answered is answered from its receipt without
  storing anything again. Only what it stores counts as arrived.
- ``silent``: the connection is accepted and the request read, and nothing is
  ever answered -- what a blackholed address does to a client, which waits for
  its own timeout. When the mode changes, every held connection is closed
  unanswered, as a connection to a platform that came back would have died.
- ``dropping``: each connection is closed as soon as its request is read, with
  no answer: still unreachable, but the client finds out at once.
"""

from __future__ import annotations

import http.server
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from kyvvu_engine import ChainHead, chain_entry_hash

ANSWERING = "answering"
SILENT = "silent"
DROPPING = "dropping"

_LOG_BATCH_SUFFIX = "/api/v1/logs/batch"


class _QuietServer(http.server.ThreadingHTTPServer):
    """A threaded server that does not print a client's broken connection.

    A client that gave up on a held connection makes the late close fail;
    that is the point of holding it, not an error worth printing.
    """

    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        return


@dataclass(frozen=True)
class PolicyRequest:
    """One policy fetch the platform answered.

    Attributes:
        instance: The ``instance`` query parameter the fetch is metered under.
        instance_header: The ``X-Kyvvu-Instance-Id`` header it carried.
        answered_at: ``time.monotonic()`` when the answer was sent.
    """

    instance: str | None
    instance_header: str | None
    answered_at: float


@dataclass(frozen=True)
class Unanswered:
    """A request that reached the platform while it was not answering.

    Attributes:
        method: The HTTP method.
        path: The request path, query included.
    """

    method: str
    path: str

    @property
    def is_trace_batch(self) -> bool:
        """Whether this was a trace export (``POST /api/v1/logs/batch``)."""
        return self.method == "POST" and urlsplit(self.path).path.endswith(_LOG_BATCH_SUFFIX)


class SwitchablePlatform:
    """One platform URL whose answering the test switches at will.

    Args:
        agent_id: The agent the policy set is served for (``X-Kyvvu-Agent-Id``).
        policies: The policy set served to a fetch until :meth:`serve_policies`
            replaces it.
    """

    def __init__(self, *, agent_id: str, policies: list[dict[str, Any]]) -> None:
        self.agent_id = agent_id
        #: Seconds an answering platform takes before it answers a policy fetch.
        self.policy_delay_seconds = 0.0
        self._policies = list(policies)
        self._mode = ANSWERING
        self._closed = False
        self._changed = threading.Condition()
        self._lock = threading.Lock()
        self._unanswered: list[Unanswered] = []
        self._policy_requests: list[PolicyRequest] = []
        self._refused: list[tuple[int, str, dict[str, Any]]] = []
        self._hashless_batches = 0
        self._rows: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._heads: dict[tuple[str, str], ChainHead] = {}
        self._receipts: dict[str, tuple[bytes, dict[str, Any]]] = {}
        platform = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server handler API
                platform._handle(self, "GET", b"")

            def do_POST(self) -> None:  # noqa: N802 - http.server handler API
                length = int(self.headers.get("Content-Length", "0") or "0")
                platform._handle(self, "POST", self.rfile.read(length) if length else b"")

            def log_message(self, *args: Any) -> None:
                pass

        self._server = _QuietServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    # --- what the test controls ---------------------------------------------

    @property
    def url(self) -> str:
        """The platform's base URL; it never changes."""
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def answer(self) -> float:
        """Start answering; return ``time.monotonic()`` at the switch."""
        return self._switch(ANSWERING)

    def go_silent(self) -> float:
        """Stop answering and hold every request; return the switch time."""
        return self._switch(SILENT)

    def drop_connections(self) -> float:
        """Close every request unanswered, held ones included; return the switch time."""
        return self._switch(DROPPING)

    def serve_policies(self, policies: list[dict[str, Any]]) -> float:
        """Serve *policies* to every later fetch; return ``time.monotonic()`` at the change."""
        with self._lock:
            self._policies = list(policies)
        return time.monotonic()

    def close(self) -> None:
        """Release every held connection and stop listening."""
        with self._changed:
            self._closed = True
            self._changed.notify_all()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    # --- what the test reads -------------------------------------------------

    @property
    def unanswered(self) -> list[Unanswered]:
        """Every request that reached the platform while it was not answering."""
        with self._lock:
            return list(self._unanswered)

    @property
    def unanswered_trace_batches(self) -> int:
        """How many trace exports reached the platform while it was not answering."""
        return sum(1 for request in self.unanswered if request.is_trace_batch)

    @property
    def policy_requests(self) -> list[PolicyRequest]:
        """Every policy fetch the platform answered, in order."""
        with self._lock:
            return list(self._policy_requests)

    @property
    def refused(self) -> list[tuple[int, str, dict[str, Any]]]:
        """Every trace batch refused, as ``(status, reason, body)``."""
        with self._lock:
            return list(self._refused)

    @property
    def hashless_batches(self) -> int:
        """How many accepted batches the platform had to chain itself."""
        with self._lock:
            return self._hashless_batches

    def stored_steps(self) -> list[dict[str, Any]]:
        """Every step the platform stored, task by task, each in chain order."""
        with self._lock:
            return [
                {**step, "task_id": task_id}
                for (_agent, task_id), rows in self._rows.items()
                for step in rows
            ]

    def chain_problems(self) -> list[str]:
        """Recompute every stored task's chain from its first entry; describe each break."""
        problems: list[str] = []
        with self._lock:
            tasks = {key: list(rows) for key, rows in self._rows.items()}
        for (agent_id, task_id), rows in tasks.items():
            previous: str | None = None
            for expected_seq, step in enumerate(rows, start=1):
                digest = chain_entry_hash(agent_id, task_id, expected_seq, step.get("input"), previous)
                if step.get("seq") != expected_seq or step.get("hash") != digest:
                    problems.append(f"task {task_id}: entry {expected_seq} does not chain")
                previous = digest
        return problems

    # --- the server side -----------------------------------------------------

    def _switch(self, mode: str) -> float:
        with self._changed:
            self._mode = mode
            self._changed.notify_all()
        return time.monotonic()

    def _handle(self, request: http.server.BaseHTTPRequestHandler, method: str, body: bytes) -> None:
        with self._changed:
            mode = self._mode
        if mode != ANSWERING:
            with self._lock:
                self._unanswered.append(Unanswered(method, request.path))
            if mode == SILENT:
                with self._changed:
                    while self._mode == SILENT and not self._closed:
                        self._changed.wait(timeout=0.5)
            # Close without a status line: the client sees the connection die.
            request.close_connection = True
            return
        path = urlsplit(request.path).path
        if method == "GET" and path.endswith("/api/v1/policies"):
            self._answer_policies(request)
        elif method == "POST" and path.endswith(_LOG_BATCH_SUFFIX):
            status, reply = self._store_batch(body, request.headers.get("Idempotency-Key"))
            self._reply(request, status, reply)
        elif method == "POST":
            self._reply(request, 201, {})
        else:
            self._reply(request, 404, {"detail": "not found"})

    def _answer_policies(self, request: http.server.BaseHTTPRequestHandler) -> None:
        if self.policy_delay_seconds:
            time.sleep(self.policy_delay_seconds)
        with self._lock:
            policies = list(self._policies)
        query = parse_qs(urlsplit(request.path).query)
        self._reply(request, 200, policies, {"X-Kyvvu-Agent-Id": self.agent_id})
        with self._lock:
            self._policy_requests.append(PolicyRequest(
                instance=(query.get("instance") or [None])[0],
                instance_header=request.headers.get("X-Kyvvu-Instance-Id"),
                answered_at=time.monotonic(),
            ))

    def _store_batch(self, raw: bytes, idempotency_key: str | None) -> tuple[int, dict[str, Any]]:
        body: dict[str, Any] = json.loads(raw)
        with self._lock:
            if idempotency_key is not None and idempotency_key in self._receipts:
                stored_raw, receipt = self._receipts[idempotency_key]
                if stored_raw == raw:
                    return 201, receipt
                return self._refuse(422, "idempotency_key_reused", body)
            key = (str(body["agent_id"]), str(body["task_id"]))
            steps: list[dict[str, Any]] = body["steps"]
            hashed = ["hash" in step for step in steps]
            if any(hashed) and not all(hashed):
                return self._refuse(422, "mixed_chain", body)
            head = self._heads.get(key, ChainHead())
            stored_ids = {row.get("action_id") for row in self._rows.get(key, [])}
            seq, previous = head.seq, head.hash
            accepted: list[dict[str, Any]] = []
            for step in steps:
                action_id = step.get("action_id")
                if action_id and action_id in stored_ids:
                    return self._refuse(409, f"action_id {action_id} already stored", body)
                if action_id:
                    stored_ids.add(action_id)
                seq += 1
                digest = chain_entry_hash(key[0], key[1], seq, step.get("input"), previous)
                if all(hashed) and step.get("seq") != seq:
                    return self._refuse(422, "seq_mismatch", body)
                if all(hashed) and step.get("hash") != digest:
                    return self._refuse(422, "hash_mismatch", body)
                previous = digest
                accepted.append({**step, "seq": seq, "hash": digest})
            if steps and not all(hashed):
                self._hashless_batches += 1
            self._rows.setdefault(key, []).extend(accepted)
            self._heads[key] = ChainHead(seq=seq, hash=previous)
            receipt = {"task_id": key[1], "steps_logged": len(steps), "hash_tail": previous}
            if idempotency_key is not None:
                self._receipts[idempotency_key] = (raw, receipt)
            return 201, receipt

    def _refuse(self, status: int, reason: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self._refused.append((status, reason, body))
        return status, {"detail": reason}

    @staticmethod
    def _reply(
        request: http.server.BaseHTTPRequestHandler,
        status: int,
        body: object,
        headers: dict[str, str] | None = None,
    ) -> None:
        data = json.dumps(body).encode()
        request.send_response(status)
        request.send_header("Content-Type", "application/json")
        request.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            request.send_header(name, value)
        request.end_headers()
        request.wfile.write(data)


def wait_until(predicate: Callable[[], object], *, timeout: float, interval: float = 0.05) -> bool:
    """Poll *predicate* until it is true or *timeout* seconds pass; return the last result."""
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return bool(predicate())
        time.sleep(interval)
