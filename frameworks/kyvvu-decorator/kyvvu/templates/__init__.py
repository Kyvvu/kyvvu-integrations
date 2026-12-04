# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Behavioral template resources from the decorator integration and other installed integrations.

The template system — loading, matching, and interpolation — lives in
:mod:`kyvvu_templates`. This package holds the decorator integration's template YAML
and helpers to load installed templates by name.
"""
from __future__ import annotations

from importlib import resources
from importlib.resources.abc import Traversable

from kyvvu_templates import BehaviorTemplate, discover_templates

_decorator_template = resources.files(__package__) / "decorator.template.yaml"


def _resource(name: str) -> Traversable:
    try:
        entry = discover_templates()[name]
    except KeyError:
        raise FileNotFoundError(name) from None
    resource = entry.load()
    if not isinstance(resource, Traversable) or not resource.is_file():
        raise ValueError(f"Template {name!r} must point to a file resource")
    return resource


class _DefaultTemplate:
    """Type of the :data:`default_template` sentinel (not for direct use)."""

    _instance: "_DefaultTemplate | None" = None

    def __new__(cls) -> "_DefaultTemplate":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "kyvvu.default_template"

    def __bool__(self) -> bool:
        return True


#: Default value of every ``template`` argument: "the built-in template for
#: this integration, or the file named by ``KV_TEMPLATE_LOCATION`` if that is
#: set". ``template=None`` is a different thing: it means *no template at all*
#: (accepted by ``Kyvvu`` for the decorator and ``add_step``, refused by the
#: callback integrations, which cannot build behaviours without one).
default_template: _DefaultTemplate = _DefaultTemplate()


def load(name: str) -> BehaviorTemplate:
    """Load an installed template by its declared name.

    Args:
        name: A name from :func:`available`.

    Returns:
        A ready-to-use :class:`~kyvvu_templates.BehaviorTemplate`.

    Raises:
        FileNotFoundError: When no template file matches *name*.
    """
    resource = _resource(name)
    with resources.as_file(resource) as path:
        return BehaviorTemplate.from_path(path)


def available() -> list[str]:
    """Names of templates supplied by the decorator integration and other installed integrations."""
    return sorted(discover_templates())


def read_source(name: str) -> str:
    """Return the YAML text of an installed template resource.

    Uses :mod:`importlib.resources`, so it works from an installed wheel, which
    has no repository path to point at.

    Args:
        name: A name from :func:`available`.

    Raises:
        FileNotFoundError: When no installed template has that name.
    """
    return _resource(name).read_text(encoding="utf-8")


__all__ = ["available", "default_template", "load", "read_source"]
