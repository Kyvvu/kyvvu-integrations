"""A capability-classed resource step records its target host from a URL, else a path.

the ACS mapping contract's mapping table: "resource by capability ... properties.target.host from
url_host or path". A ``domain.action`` capability (``datastore.read``,
``filesystem.write``, ...) maps to a ``step.resource`` whose
``properties.target.host`` names what the call reaches: the host of a URL
argument when the call carries one, otherwise the path it touches. A policy
keyed on ``properties.target.host`` (an allowed-hosts list, say) sees nothing
when that field is missing, so a datastore read against a remote URL must not
arrive host-less.
"""

from __future__ import annotations

from typing import Any

import pytest
from kyvvu_engine import ActionKind, Verb

from tests.test_mapping import mapped


def capability_call(capability: str, arguments: dict[str, str]) -> Any:
    """Map a ``toolCallRequest`` for a tool no name rule recognises, under *capability*."""
    return mapped("steps/toolCallRequest", {
        "tool": {"name": "store_client"},
        "capability": capability,
        "arguments": {name: {"value": value} for name, value in arguments.items()},
    })


@pytest.mark.parametrize("argument", ["url", "uri", "endpoint"])
def test_datastore_read_with_a_url_records_the_url_host(argument: str) -> None:
    """A datastore read against a URL names that URL's host as its target."""
    b = capability_call("datastore.read", {argument: "https://db.example.test:5432/orders"})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.GET
    assert b.properties["target"]["resource_type"] == "datastore"
    assert b.properties["target"].get("host") == "db.example.test"


@pytest.mark.parametrize("capability,verb", [
    ("datastore.write", Verb.POST),
    ("datastore.delete", Verb.DELETE),
    ("filesystem.read", Verb.GET),
])
def test_any_capability_action_with_a_url_records_the_url_host(capability: str, verb: Verb) -> None:
    """The URL-host rule holds for every capability action, not only datastore reads."""
    b = capability_call(capability, {"url": "https://files.example.test/bucket/key"})
    assert b.kind == ActionKind.step_resource and b.verb == verb
    assert b.properties["target"].get("host") == "files.example.test"


def test_a_url_host_is_preferred_over_a_path() -> None:
    """When the call carries both, the URL's host names the target, not the path."""
    b = capability_call("datastore.read", {
        "path": "/tables/orders",
        "url": "https://db.example.test/orders",
    })
    assert b.properties["target"].get("host") == "db.example.test"


@pytest.mark.parametrize("capability", ["filesystem.read", "filesystem.write", "datastore.read"])
def test_a_path_without_a_url_still_names_the_target(capability: str) -> None:
    """With no URL, the path the call touches stays the target host."""
    b = capability_call(capability, {"path": "/srv/data/orders.csv"})
    assert b.properties["target"].get("host") == "/srv/data/orders.csv"


def test_a_call_with_neither_url_nor_path_records_no_host() -> None:
    """Nothing to name means no host key, rather than an empty string."""
    b = capability_call("datastore.read", {"query": "select 1"})
    assert "host" not in b.properties["target"]
