# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Behavior templates — map framework events to Kyvvu atomic behaviors.

Templates are YAML files of first-match-wins rules. Each rule has a ``match``
block (conditions) and a ``behavior`` block; string values in ``behavior``
support ``{{ path }}`` and ``{{ path | default('fallback') }}`` interpolation
against the event context.

This package is the integration-agnostic template system (load, match,
interpolate, merge), plus the verb of an MCP tool derived from its name, which
every integration's mapper shares. Its public interface is exactly
``kyvvu_templates.__all__``; the kinds, verbs and configuration error it checks
against are the policy engine's, from ``kyvvu_engine``. The YAML templates
themselves live with their integration, which advertises each resource through
the ``kyvvu.templates`` entry-point group. Each integration loads its template
by path::

    from kyvvu_templates import BehaviorTemplate

    tpl = BehaviorTemplate.from_path("/path/to/my_template.yaml")
    fields = tpl.match({"event": "on_llm_start", "name": "ChatOpenAI"})
"""
from __future__ import annotations

import logging
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path
from typing import Any

from kyvvu_engine import Behavior

from kyvvu_templates import expressions, limits, projection
from kyvvu_templates.helpers import interpolate_dict
from kyvvu_templates.loader import load_yaml
from kyvvu_templates.matcher import _select_rule
from kyvvu_templates.merge import deep_merge
from kyvvu_templates.schema import TemplateError, validate_context_keys, validate_rules
from kyvvu_templates.verbs import derive_mcp_verb


class BehaviorTemplate:
    """A loaded template ready to match events to behavior fields.

    Instantiate via :meth:`from_path` (or the :func:`load_template` alias).

    Attributes:
        name: Template identifier (e.g. ``"my-template"``).
        version: Version string from the YAML file.
        context_keys: Immutable set of context roots declared in the YAML file.
    """

    def __init__(
        self, data: dict[str, Any], *, _rule_formats: dict[str, int] | None = None,
        _boundary_guarded: frozenset[str] | None = None,
    ) -> None:
        """Construct from a parsed YAML dict.

        Prefer :meth:`from_path` over calling this directly.

        Args:
            data: Parsed template YAML dict with ``name``, ``version``, and
                ``rules`` keys.

        Raises:
            ValueError: If *data* is not a dict, is missing ``rules``, or
                ``rules`` is not a list.
            TemplateError: (a :class:`ValueError` and a ``KyvvuConfigError``)
                when a rule is malformed. See
                :func:`kyvvu_templates.schema.validate_rules`.
        """
        try:
            limits.data_size(data, limits.MAX_TEMPLATE)
        except limits.BudgetError as exc:
            raise TemplateError(str(exc)) from exc
        if not isinstance(data, dict):
            raise ValueError("Template data must be a dict")
        if "rules" not in data:
            raise ValueError("Template data is missing required 'rules' key")
        if not isinstance(data["rules"], list):
            raise ValueError("Template 'rules' must be a list")
        format_version = data.get("format_version", 1)
        if format_version not in (1, 2):
            raise TemplateError("Unsupported format_version; expected 1 or 2")
        if format_version == 1 and any(key in data for key in ("context", "finalize")):
            raise TemplateError("context/finalize require format_version: 2")
        name = data.get("name", "unnamed")
        self.context_keys = validate_context_keys(data.get("context_keys", []))
        validate_rules(data["rules"], str(name), context_keys=self.context_keys)
        if format_version == 2:
            expressions.validate({key: value for key, value in data.items() if key != "rules"})
            for rule in data["rules"]:
                if isinstance(rule, dict) and (_rule_formats or {}).get(rule.get("id", ""), format_version) == 2:
                    expressions.validate(rule)
            for key in ("context", "finalize"):
                if not isinstance(data.get(key, {}), dict):
                    raise TemplateError(f"{key} must be a mapping")
        self._rule_formats = _rule_formats or {rule["id"]: format_version for rule in data["rules"]}
        boundary_key = data.get("boundary_key")
        if boundary_key is not None and (
            not isinstance(boundary_key, str) or not boundary_key
            or boundary_key not in self.context_keys
        ):
            raise TemplateError("boundary_key must name a declared context key")
        # The context key that marks a task boundary, declared by the template.
        self._boundary_key: str | None = boundary_key
        # Ids of format-2 overlay rules that do not state the boundary key: they
        # never match while that key is true in the derived context.
        self._boundary_guarded: frozenset[str] = frozenset(_boundary_guarded or ())
        # Overlay results already distinguish guarded user rules from shipped rules.
        self._is_overlay = _boundary_guarded is not None
        self._data: dict[str, Any] = data
        self.name: str = name
        self.version: str = str(data.get("version", ""))
        self._rules: list[dict[str, Any]] = data["rules"]

    @classmethod
    def from_path(cls, path: str | Path) -> BehaviorTemplate:
        """Load a template from a YAML file.

        Args:
            path: Filesystem path to a ``.yaml`` template file.

        Returns:
            A ready-to-use :class:`BehaviorTemplate`.

        Raises:
            FileNotFoundError: When *path* does not exist.
            ImportError: When ``pyyaml`` is not installed.
            ValueError: When the file is malformed.
        """
        return cls(load_yaml(Path(path)))

    def match(self, context: dict[str, Any]) -> dict[str, Any] | None:
        """Return behavior fields for the first matching rule.

        Evaluation stops at the first rule whose ``match`` block fully matches
        the context (first-match-wins). String values in the returned dict are
        already interpolated from *context*.

        Args:
            context: Event or call context dict.

        Returns:
            Dict with behavior fields (``kind``, ``verb``, ``step_name``,
            ``properties``, ...), or ``None`` when no rule matches.
            Truncated source/output paths are recorded in
            ``properties.template_truncation``.

        Raises:
            limits.BudgetError: Evaluation cannot finish within the event budget.
        """
        return self._map(context)

    def _map(self, context: dict[str, Any], *, finalize_unmatched: bool = False) -> dict[str, Any] | None:
        try:
            with limits.event_budget(limits.data_size(context, 2**63 - 1)):
                prepared = self._prepare_context(context)
                rules = self._rules
                if self._boundary_guarded and self._boundary_key and prepared.get(self._boundary_key):
                    rules = [rule for rule in rules if rule["id"] not in self._boundary_guarded]
                rule = _select_rule(rules, prepared)
                if rule is None and not finalize_unmatched:
                    return None
                matched = interpolate_dict(
                    rule['behavior'], prepared, typed_expressions=self._rule_formats[rule['id']] == 2,
                ) if rule is not None else {}
                scope = {**prepared, "matched": matched}
                result = {**matched, **expressions.render(self._data.get("finalize", {}), scope)}
                result = projection.payload(result)
                limits.data_size(result)
                return result
        except limits.BudgetError as exc:
            self._warn_budget(exc)
            raise

    @staticmethod
    def copy_payload(fields: dict[str, Any], input_data: Any) -> dict[str, Any]:
        """Bound a separately captured input using the same payload contract.

        Frameworks supplying input outside the template must use the returned
        input and properties when constructing the recorded step.
        """
        fields = {**fields, "input": input_data}
        with limits.event_budget(limits.data_size(fields, 2**63 - 1)):
            return projection.payload(fields)

    def _warn_budget(self, exc: Exception) -> None:
        logging.getLogger("kyvvu.templates").warning(
            "Template %s evaluation budget exceeded (%s); mapping failed", self.name, str(exc),
        )

    def prepare_context(self, context: dict[str, Any]) -> dict[str, Any]:
        """Derive values over the full event; budget failures propagate."""
        try:
            with limits.event_budget(limits.data_size(context, 2**63 - 1)):
                return self._prepare_context(context)
        except limits.BudgetError as exc:
            self._warn_budget(exc)
            raise

    def _prepare_context(self, context: dict[str, Any]) -> dict[str, Any]:
        limits.current().tick()
        if self._data.get("format_version", 1) == 1:
            return dict(context)
        scope = {**context, "raw": context}
        for name, value in self._data.get("context", {}).items():
            scope[name] = expressions.render(value, scope)
        return scope

    def overlay(self, data: dict[str, Any] | BehaviorTemplate, *, extend: bool = False) -> BehaviorTemplate:
        """Replace rules (or prepend them), inheriting the capture context.

        Replacements retain only explicitly declared replacement rules and
        legacy protected rules. Explicit context/finalize values override defaults.
        """
        overlay_data = data._data if isinstance(data, BehaviorTemplate) else data
        keys = sorted(self.context_keys | validate_context_keys(overlay_data.get("context_keys", [])))
        source = data if isinstance(data, BehaviorTemplate) else BehaviorTemplate({
            "format_version": data.get("format_version", 1),
            "context_keys": keys, "rules": data.get("rules", []),
        })
        merged = deep_merge(self._data, overlay_data)
        merged["context_keys"] = keys
        merged["format_version"] = max(self._data.get("format_version", 1), source._data.get("format_version", 1))
        protected_ids = self._data.get("legacy_protected_rules", []) if source._data.get("format_version", 1) == 1 else []
        protected = [rule for rule in self.rules if rule["id"] in protected_ids]
        retained_ids = set(protected_ids) | set(self._data.get("replacement_rules", []))
        inherited = self.rules if extend else [rule for rule in self.rules if rule["id"] in retained_ids]
        used = {rule["id"] for rule in inherited}
        formats = {rule["id"]: self._rule_formats[rule["id"]] for rule in inherited}
        guarded = {rule["id"] for rule in inherited if rule["id"] in self._boundary_guarded}
        # A format-2 overlay is not kept behind the legacy protected rules, so in
        # a template whose boundary_key can be true for an ordinary event (the
        # first event of a session can also be its task.start) its rules would
        # also match that boundary. A user rule matches a boundary only if its
        # match states the boundary key; one that does not is guarded.
        boundary_key = merged.get("boundary_key")
        guard_new = (
            not source._is_overlay and source._data.get("format_version", 1) == 2
            and isinstance(boundary_key, str)
        )
        user_rules = []
        for rule in source.rules:
            rule_id = rule["id"]
            while rule_id in used:
                rule_id = "user:" + rule_id
            used.add(rule_id)
            user_rules.append({**rule, "id": rule_id})
            formats[rule_id] = source._rule_formats[rule["id"]]
            if guard_new and boundary_key not in rule.get("match", {}):
                logging.getLogger("kyvvu.templates").warning(
                    "Overlay rule %s does not state boundary key %s in match; "
                    "it will not match task boundaries", rule_id, boundary_key,
                )
                guarded.add(rule_id)
            elif rule["id"] in source._boundary_guarded:
                guarded.add(rule_id)
        merged["rules"] = protected + user_rules + [rule for rule in inherited if rule["id"] not in protected_ids]
        return BehaviorTemplate(merged, _rule_formats=formats, _boundary_guarded=frozenset(guarded))

    def declared_names(self, *, lowercase: bool = False) -> list[str]:
        """Literal names declared by trusted rules, excluding regex patterns."""
        import re

        names: list[str] = []
        for rule in self.rules:
            match = rule.get("match", {})
            literal = match.get("tool_name")
            candidates = [literal] if isinstance(literal, str) else []
            pattern = match.get("name_pattern", "")
            if isinstance(pattern, str):
                candidates += pattern.removeprefix("^").removesuffix("$").strip("()").split("|")
            for candidate in candidates:
                candidate = candidate.strip()
                if lowercase:
                    candidate = candidate.lower()
                if re.fullmatch(r"[A-Za-z0-9_]+" if lowercase else r"[A-Za-z][A-Za-z0-9_]*", candidate) and candidate not in names:
                    names.append(candidate)
        return names

    def capture(self, context: dict[str, Any], **envelope: Any) -> Behavior:
        """Apply mapping and coerce captured fields through the engine boundary.

        Envelope fields (identity, time, sequence) come from the transport.
        A claimed name becomes trusted only if a template rule declares it.
        """
        from kyvvu_engine import Behavior, capture_step_name, to_ijson_capture

        matched = self._map(context, finalize_unmatched=True) or {}
        fields = dict(matched)
        trusted = fields.pop("trusted_step_name", None)
        fields.setdefault("kind", "step.unknown")
        fields["step_name"] = capture_step_name(fields.get("step_name"), fallback=fields["kind"])
        fields["verb"] = fields.get("verb") or None
        for key in ("input", "output", "properties", "meta"):
            if fields.get(key) is not None:
                fields[key] = to_ijson_capture(fields[key], truncate=False)
        behavior = Behavior(**{**fields, **envelope})
        if trusted is None:
            return behavior
        candidate = trusted.lower() if self._data.get("casefold_names", False) else trusted
        names = self.declared_names(lowercase=bool(self._data.get("casefold_names", False)))
        return behavior.with_trusted_step_name(trusted if candidate in names else "")

    @property
    def rules(self) -> list[dict[str, Any]]:
        """Read-only copy of the rule dicts (without interpolation applied)."""
        return list(self._rules)

    def __repr__(self) -> str:
        """Return the template's name, version and rule count."""
        return (
            f"BehaviorTemplate(name={self.name!r}, "
            f"version={self.version!r}, rules={len(self._rules)})"
        )


def load_template(path: str | Path) -> BehaviorTemplate:
    """Load a template from a YAML file (alias for :meth:`BehaviorTemplate.from_path`)."""
    return BehaviorTemplate.from_path(path)


def discover_templates() -> dict[str, EntryPoint]:
    """Find template resource declarations from installed distributions."""
    templates: dict[str, EntryPoint] = {}
    providers: dict[str, str] = {}
    for entry in entry_points(group="kyvvu.templates"):
        if entry.dist is None:
            raise ValueError(f"Template {entry.name!r} has no declaring distribution")
        provider = entry.dist.name
        if previous := providers.get(entry.name):
            raise ValueError(f"Template {entry.name!r} is declared by both {previous!r} and {provider!r}")
        templates[entry.name] = entry
        providers[entry.name] = provider
    return templates


__all__ = [
    "BehaviorTemplate",
    "TemplateError",
    "deep_merge",
    "derive_mcp_verb",
    "discover_templates",
    "load_template",
]
