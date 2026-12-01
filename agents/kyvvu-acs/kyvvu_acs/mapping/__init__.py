# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Map ACS hooks to AAG ``Behavior`` objects.

This subpackage imports ``kyvvu_engine``, ``kyvvu_templates`` and the
:class:`~kyvvu_acs.acs.decider.Hook` boundary type — nothing else from
``kyvvu_acs``. It never imports ``kyvvu_acs.acs.server`` or
``kyvvu_acs.guardian``, so it can be tested by feeding hooks straight to
:func:`to_behavior` without the wire layer or the runner. When
``kyvvu-integration-factory`` lands this folder moves onto the factory skeleton
untouched.

Two public functions:

* :func:`build_context` — flatten a hook into the template match context.
* :func:`to_behavior` — turn a hook into a :class:`kyvvu_engine.Behavior`.

:data:`IGNORED_METHODS` names, in one place, the ACS method tails that carry no
AAG step and why (the AAG↔ACS mapping document §5.4). The 19 methods and their
eligibility live only in :mod:`kyvvu_acs.acs.hooks`.
"""

from __future__ import annotations

from kyvvu_acs.mapping.context import build_context
from kyvvu_acs.mapping.mapper import (
    TEMPLATE_PATH,
    declared_tool_names,
    is_message_trigger,
    load_acs_template,
    merge_overlay_template,
    to_behavior,
)

#: Method tails deliberately carrying no AAG step, with the reason (§5.4).
IGNORED_METHODS: dict[str, str] = {
    "turnStart": (
        "AAG has no turn level between task and step (§5.4 Turns): a turn is "
        "one cycle of agent work inside a session, and AAG groups steps only "
        "into a task. A user-message turn is already visible as the "
        "step.message GET that received it; a per-turn boundary has no AAG type."
    ),
    "turnEnd": (
        "No AAG turn level (§5.4 Turns). AAG carries taint across the whole "
        "task, so 'deny consequential actions after an untrusted turn' already "
        "holds; what AAG cannot express is a per-turn count, because it does "
        "not group steps into turns."
    ),
    "preCompact": (
        "AAG records the path outside the model's context (§5.4 Compaction), so "
        "compacting that context does not change the path. ACS needs compaction "
        "hooks only to carry content provenance over a rewrite."
    ),
    "postCompact": (
        "AAG records the path outside the model's context (§5.4 Compaction), so "
        "compacting that context does not change the path."
    ),
}

__all__ = [
    "IGNORED_METHODS",
    "TEMPLATE_PATH",
    "build_context",
    "declared_tool_names",
    "is_message_trigger",
    "load_acs_template",
    "merge_overlay_template",
    "to_behavior",
]
