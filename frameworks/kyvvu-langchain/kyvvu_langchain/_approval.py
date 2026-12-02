"""Bind human answers to request content using public interrupt values only."""
from contextvars import ContextVar
import hashlib
import json
from typing import Any


def approval_request(
    name: str, question: str, requested_call: dict[str, Any] | None, occurrence: str = "",
) -> dict[str, Any]:
    """Build a stable, JSON-compatible request and its content token."""
    fingerprint = None if requested_call is None else _digest(requested_call)
    payload = {"kind": "kyvvu.approval", "name": name, "question": question,
               "call_fingerprint": fingerprint, "occurrence": occurrence}
    return {**payload, "kyvvu_approval": _digest(payload)}


def _digest(value: dict[str, Any]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def approval_answer(interrupt_value: object, approved: bool) -> dict[str, Any]:
    """Build a resume answer from a Kyvvu interrupt's ``value``.

    Pass the result to ``Command(resume=...)``. For multiple pending interrupts,
    use ``Command(resume={item.id: approval_answer(item.value, True)})``.
    Native interrupts and non-boolean decisions are refused.
    """
    if (not isinstance(interrupt_value, dict) or interrupt_value.get("kind") != "kyvvu.approval"
            or not isinstance(interrupt_value.get("kyvvu_approval"), str) or not interrupt_value["kyvvu_approval"]):
        raise ValueError("Expected a Kyvvu approval interrupt value")
    if type(approved) is not bool:
        raise ValueError("Approval decision must be a boolean")
    return {"kyvvu_approval": interrupt_value["kyvvu_approval"], "approved": approved}


def validate_answer(answer: Any, payload: dict[str, Any]) -> bool:
    """Refuse unbound answers before granting any permission."""
    if (not isinstance(answer, dict) or answer.get("kyvvu_approval") != payload["kyvvu_approval"]
            or type(answer.get("approved")) is not bool):
        raise ValueError(
            "Kyvvu approval answer must echo the current approval request token and a boolean approved value",
        )
    return bool(answer["approved"])


# Runtime is a per-node execution object. Its execution_info.task_id is stable
# across replay; the object itself changes on replay, resetting the local ordinal.
_position: ContextVar[tuple[Any, int] | None] = ContextVar('kyvvu_approval_position', default=None)


def occurrence_id() -> str:
    """Use the public node execution identity and this execution's call ordinal."""
    from langgraph.runtime import get_runtime

    runtime = get_runtime()
    if runtime is None:
        raise RuntimeError("No LangGraph node execution")
    info = runtime.execution_info
    if info is None or not info.task_id:
        raise RuntimeError('Native approval requires a LangGraph node execution identity')
    previous = _position.get()
    index = previous[1] if previous is not None and previous[0] is runtime else 0
    _position.set((runtime, index + 1))
    return _digest({'namespace': info.checkpoint_ns, 'task_id': info.task_id, 'index': index})
