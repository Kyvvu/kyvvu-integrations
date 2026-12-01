# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Load-time validation of a template's rules.

A template used to load whatever it was given. ``match`` and ``behavior`` both
defaulted to ``{}``, so a rule written with the wrong keys (the docs once
showed ``conditions:`` and ``output:``) matched every event and returned
nothing, and the first such rule hid all the rules after it. Nothing said so.

:func:`validate_rules` makes the file say what is wrong, once, when it is
loaded, naming the rule and the fix. The checks:

* every rule is a mapping with exactly the keys ``id``, ``description``,
  ``match`` and ``behavior``; ``conditions`` and ``output`` get a hint naming
  the keys that replaced them;
* ``match`` and ``behavior`` are both present and both mappings. A catch-all
  is written as an explicit ``match: {}``;
* every ``id`` is present, a string, and unique;
* a ``name_pattern`` compiles;
* ``behavior`` uses only :data:`BEHAVIOR_KEYS`, and a literal ``kind`` or
  ``verb`` is a member of its enum. A value containing ``{{`` is resolved per
  event and is checked by the consumer when it is used;
* a ``match`` key outside :data:`KNOWN_MATCH_KEYS` is **not** an error, because
  context keys and dot-paths are open-ended, but it is logged once so a typo is
  visible.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from kyvvu_engine import ActionKind, KyvvuConfigError, Verb

from kyvvu_templates import limits
from kyvvu_templates.bounded_regex import compile_pattern
from kyvvu_templates.condition_evaluator import PATTERN_KEYS

logger = logging.getLogger("kyvvu.templates")

RULE_KEYS: frozenset[str] = frozenset({"id", "description", "match", "behavior"})
"""The keys a rule may carry."""

BEHAVIOR_KEYS: frozenset[str] = frozenset(
    {"kind", "step_name", "verb", "properties", "output", "input", "meta", "aag_version"}
)
"""The fields a rule's ``behavior`` may set.

Derived from shipped templates and patterns (SDK, kyvvu-claude). A gate pattern
may also carry a completed decision in ``output``.
"""

KNOWN_MATCH_KEYS: frozenset[str] = frozenset({
    # Regex keys (see condition_evaluator.PATTERN_KEYS).
    *PATTERN_KEYS,
    # Context keys the integrations and kyvvu-claude build today. Only the
    # first segment of a dot-path is compared.
    "event", "name", "kind", "verb", "kwargs", "tool_name",
    "serialized", "metadata", "tags", "inputs", "input", "outputs", "data",
    "error", "error_type", "status", "result", "task_id", "description",
    "documents_retrieved", "crewai_metadata", "decision",
    "file_path", "glob_path", "pattern", "notebook_path", "url", "query",
    "question", "skill_name", "recipient", "command",
    "is_mcp", "mcp_server", "mcp_tool", "mcp_verb",
    "classification", "is_bash_write",
    # Context keys kyvvu-acs's context builder (kyvvu_acs.mapping.context) sets.
    "method", "tool_id", "capability", "capability_domain", "capability_action",
    "capability_verb", "has_capability_action", "is_credential_capability",
    "capability_resource_type", "operation", "raw_command", "command_host",
    "command_trust", "exec_kind", "exec_verb", "trigger_type", "arguments",
    "first_string_argument", "argument_names", "has_command_argument",
    "has_path_argument", "has_url_argument", "url_host", "resource_host", "path",
    "is_boundary", "lifecycle", "reason", "outcome", "mcp_method", "skill_id", "provenance_origins",
})
"""Match keys that correspond to a context the code actually builds.

A key outside this set is allowed (a custom integration defines its own
context) but logs one warning per template load.
"""

#: A match key that used to work and was removed, mapped to the hint to give.
#: Such a key is an error, not a warning. Add one line here when removing a key.
REMOVED_MATCH_KEYS: dict[str, str] = {
    "function_name_pattern": "`function_name_pattern` was removed; use `name_pattern`",
    "step_type": "`step_type` was renamed; use `kind`",
}

_LEGACY_RULE_KEYS = {
    "name": "id",
    "conditions": "match",
    "output": "behavior",
}


class TemplateError(KyvvuConfigError, ValueError):
    """A template file is malformed. The message names the rule and the fix.

    Also a :class:`ValueError`, which is what the loader raised for the
    structural problems it already caught.
    """


def validate_rules(rules: list[Any], template_name: str = "template") -> None:
    """Validate a template's rule list, raising on the first problem found.

    Args:
        rules: The parsed ``rules`` list.
        template_name: Used in messages.

    Raises:
        TemplateError: Naming the rule and what to change.
    """
    seen_ids: dict[str, int] = {}
    unknown_match: dict[str, str] = {}
    for index, rule in enumerate(rules):
        where = f"template {template_name!r}, rule #{index + 1}"
        if not isinstance(rule, dict):
            raise TemplateError(
                f"{where}: a rule must be a mapping with 'id', 'match' and "
                f"'behavior', got {type(rule).__name__}."
            )
        rule_id = rule.get("id")
        if isinstance(rule_id, str) and rule_id:
            where = f"template {template_name!r}, rule {rule_id!r}"
        _check_keys(rule, where)
        _check_id(rule_id, where, index, seen_ids)
        _check_match(rule["match"], where, unknown_match)
        _check_behavior(rule["behavior"], where)
    for key, where in unknown_match.items():
        logger.warning(
            "%s: match key %r is not a context key any Kyvvu integration "
            "sets; if it is a typo the rule will never match.",
            where, key,
        )


def _check_keys(rule: dict[str, Any], where: str) -> None:
    legacy = [k for k in rule if k in _LEGACY_RULE_KEYS]
    if legacy:
        renames = ", ".join(f"'{k}' -> '{_LEGACY_RULE_KEYS[k]}'" for k in legacy)
        raise TemplateError(
            f"{where}: {', '.join(repr(k) for k in legacy)} "
            f"{'is not a rule key' if len(legacy) == 1 else 'are not rule keys'}; "
            f"rename {renames}. A rule has 'id', 'match' and 'behavior'."
        )
    for key in rule:
        if key not in RULE_KEYS:
            raise TemplateError(
                f"{where}: unknown rule key {key!r}. Allowed keys: "
                f"{', '.join(sorted(RULE_KEYS))}."
            )
    for required in ("match", "behavior"):
        if required not in rule:
            extra = (
                " A catch-all rule is written as an explicit 'match: {}'."
                if required == "match" else ""
            )
            raise TemplateError(f"{where}: missing required key '{required}'.{extra}")


def _check_id(
    rule_id: Any, where: str, index: int, seen_ids: dict[str, int]
) -> None:
    if not isinstance(rule_id, str) or not rule_id:
        raise TemplateError(
            f"{where}: missing 'id'. Every rule needs a unique, non-empty "
            f"string id."
        )
    if rule_id in seen_ids:
        raise TemplateError(
            f"{where}: duplicate id {rule_id!r} (first used by rule "
            f"#{seen_ids[rule_id] + 1}, again at rule #{index + 1}). Rule ids "
            f"must be unique."
        )
    seen_ids[rule_id] = index


def _check_match(match: Any, where: str, unknown: dict[str, str]) -> None:
    if not isinstance(match, dict):
        raise TemplateError(
            f"{where}: 'match' must be a mapping of context key to expected "
            f"value (use 'match: {{}}' for a catch-all), got "
            f"{type(match).__name__}."
        )
    for key, expected in match.items():
        if not isinstance(key, str):
            raise TemplateError(f"{where}: match key {key!r} must be a string.")
        root_key = key.split(".", 1)[0]
        if root_key in REMOVED_MATCH_KEYS:
            raise TemplateError(f"{where}: match key {key!r}: {REMOVED_MATCH_KEYS[root_key]}")
        if key in PATTERN_KEYS:
            _check_regex(key, expected, where)
        elif root_key not in KNOWN_MATCH_KEYS:
            unknown.setdefault(key, where)


def _check_regex(key: str, pattern: Any, where: str) -> None:
    if not isinstance(pattern, str):
        raise TemplateError(
            f"{where}: '{key}' must be a regex string, got {type(pattern).__name__}."
        )
    try:
        compile_pattern(pattern)
    except (re.error, limits.BudgetError) as exc:
        raise TemplateError(
            f"{where}: '{key}' is not a valid regex ({exc}): {pattern!r}."
        ) from exc


def _check_behavior(behavior: Any, where: str) -> None:
    if not isinstance(behavior, dict):
        raise TemplateError(
            f"{where}: 'behavior' must be a mapping of step fields, got "
            f"{type(behavior).__name__}."
        )
    for key in behavior:
        if key not in BEHAVIOR_KEYS:
            if key == "step_type":
                raise TemplateError(f"{where}: behavior key 'step_type' was renamed; use 'kind'.")
            raise TemplateError(
                f"{where}: unknown behavior key {key!r}. Allowed keys: "
                f"{', '.join(sorted(BEHAVIOR_KEYS))}."
            )
    for key, enum in (("kind", ActionKind), ("verb", Verb)):
        value = behavior.get(key)
        if value is None or (isinstance(value, str) and "{{" in value) or (isinstance(value, dict) and "$expr" in value):
            continue
        valid = [m.value for m in enum]
        if value not in valid:
            raise TemplateError(
                f"{where}: behavior {key} {value!r} is not one of "
                f"{', '.join(valid)}."
            )
    props = behavior.get("properties")
    if props is not None and not isinstance(props, dict):
        raise TemplateError(
            f"{where}: behavior 'properties' must be a mapping, got "
            f"{type(props).__name__}."
        )
    output = behavior.get("output")
    if output is not None and not isinstance(output, dict):
        raise TemplateError(
            f"{where}: behavior 'output' must be a mapping, got "
            f"{type(output).__name__}."
        )
