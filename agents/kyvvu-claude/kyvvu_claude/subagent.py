"""Sub-agent correlation tagging for the flat task trail (issue #237).

kyvvu-claude merges every sub-agent's inner tool calls into the parent
session's single flat task trail. Flat *storage* is correct, but treating the
trail as a pure total order discards real structure at the sub-agent boundary.
Two partial orders are meaningful and recoverable from flat storage by
*stamping* each step — without nesting, hierarchy, or per-sub-agent ``task_id``:

* **Within a single sub-agent** — its own read-then-exec sequence is ordered;
  flat-merge by completion time can splice a sibling's step into the middle of
  it. Reconstruct by grouping on the sub-agent tag and ordering by ``seq``.
* **Parent -> child** ("read ``.env``, then delegate") — a platform-guaranteed
  happens-before. Reconstruct via a back-reference from each child step to the
  parent ``Agent``/``Task`` step that spawned its sub-agent.

The discriminator comes straight from the hook payload: a sub-agent's inner
``PreToolUse``/``PostToolUse`` calls carry
``transcript_path = …/{sessionId}/subagents/agent-{agentId}.jsonl`` — a separate
file per sub-agent. The parent's calls carry the main session transcript. So the
transcript path alone separates siblings and the parent; no transcript-content
parsing is required.

**Enforcement is unaffected.** These tags are for storage/reconstruction only.
Policy replay stays whole-task (conservative): a secret read in one sub-agent
still taints exec anywhere in the task. Scoping replay to a lineage would weaken
enforcement and is deliberately not done.
"""

from __future__ import annotations

import re
from typing import Any

# Matches a sub-agent transcript path, capturing the agent id segment.
# Example: /home/u/.claude/projects/<proj>/<sessionId>/subagents/agent-7af3.jsonl
_SUBAGENT_PATH = re.compile(r"/subagents/agent-([^/]+?)\.jsonl$", re.IGNORECASE)

# The tag used for the parent (main) transcript — steps that are NOT inside any
# sub-agent. A concrete string (rather than ``None``) keeps the stamp uniform
# and groupable in downstream reconstruction.
MAIN_TAG = "main"

# Property key under which the correlation stamp is written.
PROP_KEY = "kyvvu.subagent"


def subagent_tag(transcript_path: str | None) -> str:
    """Derive a sub-agent correlation tag from a hook ``transcript_path``.

    Args:
        transcript_path: The ``transcript_path`` field from a hook event. For a
            sub-agent's inner tool call this is
            ``…/subagents/agent-{agentId}.jsonl``; for the parent it is the main
            session transcript.

    Returns:
        The captured ``agentId`` for a sub-agent transcript, or :data:`MAIN_TAG`
        for the parent transcript (or when *transcript_path* is missing).
    """
    if not transcript_path:
        return MAIN_TAG
    m = _SUBAGENT_PATH.search(transcript_path)
    return m.group(1) if m else MAIN_TAG


def is_subagent(transcript_path: str | None) -> bool:
    """Return ``True`` when *transcript_path* belongs to a sub-agent.

    Args:
        transcript_path: The ``transcript_path`` field from a hook event.

    Returns:
        ``True`` if the path is a per-sub-agent transcript, else ``False``.
    """
    return bool(transcript_path) and bool(_SUBAGENT_PATH.search(transcript_path or ""))


def stamp(
    behavior_dict: dict[str, Any],
    *,
    tag: str,
    depth: int,
    spawn_seq: int | None = None,
) -> dict[str, Any]:
    """Stamp a serialized behavior with its sub-agent correlation tag.

    Writes :data:`PROP_KEY` into ``behavior_dict["properties"]`` in place and
    returns the same dict for convenience. The stamp carries:

    * ``id`` — the correlation tag (:func:`subagent_tag` output);
    * ``depth`` — 0 for the parent, 1 for a first-level sub-agent;
    * ``spawn_seq`` — the parent ``Agent``/``Task`` step that spawned this
      sub-agent, when known (the parent -> child back-reference). Omitted for
      parent-level steps and for sub-agent steps whose spawn is not yet linked.
    * ``spawn_link`` — ``"recency"`` when a spawn step is present, indicating
      that the back-reference is approximate.

    Args:
        behavior_dict: A behavior serialized via ``Behavior.model_dump(...)``.
        tag: The correlation tag for this step.
        depth: Sub-agent nesting depth (0 = parent/main).
        spawn_seq: The spawning step number, or ``None``.

    Returns:
        The mutated *behavior_dict*.
    """
    props = behavior_dict.setdefault("properties", {})
    stamp_val: dict[str, Any] = {"id": tag, "depth": depth}
    if spawn_seq is not None:
        stamp_val["spawn_seq"] = spawn_seq
        stamp_val["spawn_link"] = "recency"
    props[PROP_KEY] = stamp_val
    return behavior_dict
