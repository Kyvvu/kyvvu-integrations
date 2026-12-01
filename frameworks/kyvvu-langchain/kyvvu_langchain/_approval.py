"""Bind interrupt answers to durable requests, independently of handler lifetime."""
from importlib import import_module
from typing import Any


def _snapshot_request(
    payload: dict[str, Any], checkpoint_config: dict[str, Any], node_id: str,
) -> dict[str, Any]:
    """Checkpoint the identity before interrupting, rejecting native substitution.

    This task runs only for a new approval position. On replay LangGraph returns
    its saved result, so changed code cannot replace the original identity.
    A native interrupt has no snapshot: inspect the parent's pending interrupt
    before creating one so its answer cannot be adopted by a new approval.
    """
    config = import_module("langgraph.config").get_config()["configurable"]
    checkpointer = config["__pregel_checkpointer"]
    saved = checkpointer.get_tuple(checkpoint_config)
    if saved is None:
        raise ValueError("Kyvvu approval request has no checkpoint")
    for task_id, channel, interrupts in saved.pending_writes or ():
        if task_id == node_id and channel == "__interrupt__":
            for item in interrupts:
                value = item.value
                if not isinstance(value, dict) or set(value) != set(payload) or value.get("kind") != payload["kind"]:
                    raise ValueError("Kyvvu approval request does not match checkpointed native interrupt")
    return payload


def checkpoint_request(payload: dict[str, Any]) -> None:
    """Compare a request with its durable identity before consuming an answer.

    LangGraph does not expose interrupt payloads to interrupt() on resume. The
    small checkpointed task preserves them across all node replays, including
    earlier approvals before the most recent pause. Internal configuration keys
    are confined here; no permission is stored in the handler.
    """
    config = import_module("langgraph.config").get_config()["configurable"]
    namespace = config["checkpoint_ns"].rpartition("|")[0]
    checkpoint_config = {"configurable": {
        "thread_id": config["thread_id"], "checkpoint_ns": namespace,
        "checkpoint_id": config["checkpoint_map"][namespace],
    }}
    snapshot = import_module("langgraph.func").task(_snapshot_request)
    original = snapshot(payload, checkpoint_config, config["__pregel_task_id"]).result()
    if original != payload:
        raise ValueError("Kyvvu approval request does not match checkpointed approval request")
