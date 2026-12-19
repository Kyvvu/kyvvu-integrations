# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Load the vendored ACS JSON schemas and validate envelopes against them.

The schemas ship inside the installed wheel as the ``schema_data`` data
directory of ``kyvvu_acs.acs``, so they are read with
:mod:`importlib.resources` rather than a filesystem path — that works
identically in-tree and from an installed wheel.

Every schema carries a canonical ``$id`` (the upstream GitHub Pages URL). We
register every vendored schema under its ``$id`` in a :mod:`referencing`
registry; the schemas' relative ``$ref``s (``../provenance.json``,
``request-envelope.json#/$defs/Signature``, …) then resolve against the
referring schema's ``$id`` base with no filesystem lookups.

Validation is two-layer: the request-envelope schema checks the JSON-RPC +
``params`` shape, and the per-method hook schema checks ``params.payload``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

# The vendored schemas ship as a data subdirectory of the wire package (shipped
# as package-data). Anchoring on the regular package ``kyvvu_acs.acs`` and
# navigating to ``schema_data`` keeps ``files()`` on a concrete path: a
# top-level data-only directory is a namespace package, and ``files()`` on one
# raises ``NotADirectoryError`` under Python 3.11 (MultiplexedPath).
_SCHEMA_ANCHOR = "kyvvu_acs.acs"
_SCHEMA_SUBDIR = "schema_data"

# Map each ACS method to the schema that validates its ``params.payload``,
# keyed by the full JSON-RPC method name. A ``#`` fragment names a ``$defs``
# entry inside the file: ``handshake/hello`` carries a ClientHello.
_METHOD_PAYLOAD_SCHEMA: dict[str, str] = {
    "steps/sessionStart": "hooks/session-start.json",
    "steps/sessionEnd": "hooks/session-end.json",
    "steps/agentTrigger": "hooks/agent-trigger.json",
    "steps/turnStart": "hooks/turn-start.json",
    "steps/turnEnd": "hooks/turn-end.json",
    "steps/userMessage": "hooks/user-message.json",
    "steps/agentResponse": "hooks/agent-response.json",
    "steps/knowledgeRetrieval": "hooks/knowledge-retrieval.json",
    "steps/memoryContextRetrieval": "hooks/memory-context-retrieval.json",
    "steps/memoryStore": "hooks/memory-store.json",
    "steps/toolCallRequest": "hooks/tool-call-request.json",
    "steps/toolCallResult": "hooks/tool-call-result.json",
    "steps/preCompact": "hooks/pre-compact.json",
    "steps/postCompact": "hooks/post-compact.json",
    "steps/subagentStart": "hooks/subagent-start.json",
    "steps/subagentStop": "hooks/subagent-stop.json",
    "steps/skillRegister": "hooks/skill-register.json",
    "steps/skillLoad": "hooks/skill-load.json",
    "steps/skillUnload": "hooks/skill-unload.json",
    "system/ping": "hooks/system-ping.json",
    "handshake/hello": "handshake.json#/$defs/ClientHello",
}


class EnvelopeError(Exception):
    """A validation failure against the ACS schemas.

    Carries a short human message naming the first offending path. The server
    answers it with the JSON-RPC error ``INVALID_REQUEST`` (-32600), in an HTTP
    200 response, so a shim always reads JSON back.
    """

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


def _iter_schema_files(root: Traversable) -> list[Traversable]:
    """Recursively collect every ``.json`` resource under *root*."""
    found: list[Traversable] = []
    for entry in root.iterdir():
        if entry.is_dir():
            found.extend(_iter_schema_files(entry))
        elif entry.name.endswith(".json"):
            found.append(entry)
    return found


@lru_cache(maxsize=1)
def _registry() -> Registry[Any]:
    """Build a :mod:`referencing` registry of every vendored schema.

    Each schema is registered under its own ``$id``. Schemas without an ``$id``
    (e.g. the ``pin.json`` manifest) are skipped — only JSON-Schema resources
    belong in the registry.

    Returns:
        A populated, frozen :class:`referencing.Registry`.
    """
    resources: list[tuple[str, Resource[Any]]] = []
    root = files(_SCHEMA_ANCHOR) / _SCHEMA_SUBDIR
    for entry in _iter_schema_files(root):
        try:
            doc = json.loads(entry.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(doc, dict):
            continue
        schema_id = doc.get("$id")
        if not isinstance(schema_id, str) or not schema_id:
            continue
        resources.append((schema_id, Resource.from_contents(doc, default_specification=DRAFT202012)))
    return Registry().with_resources(resources)


@lru_cache(maxsize=None)
def _load_schema(relpath: str) -> dict[str, Any]:
    """Load one vendored schema document by its path under ``schema_data``."""
    resource = files(_SCHEMA_ANCHOR) / _SCHEMA_SUBDIR
    for part in relpath.split("/"):
        resource = resource / part
    out: dict[str, Any] = json.loads(resource.read_text(encoding="utf-8"))
    return out


@lru_cache(maxsize=None)
def _validator_for(ref: str) -> Draft202012Validator:
    """Return a cached validator for the schema at *ref*, with the registry.

    *ref* is a path under ``schema_data``, optionally with a ``#`` JSON-pointer
    fragment naming a subschema, which is resolved through the registry.

    Formats are asserted, not just annotated: a ``request_id`` that is not a
    ``uuid`` or a ``timestamp`` that is not an RFC 3339 ``date-time`` is an
    invalid envelope. (``date-time`` is checked only when ``rfc3339-validator``
    is installed, which is why it is a runtime dependency.)
    """
    relpath, _, fragment = ref.partition("#")
    schema = _load_schema(relpath)
    if fragment:
        schema = {"$ref": f"{schema['$id']}#{fragment}"}
    return Draft202012Validator(
        schema, registry=_registry(), format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


def supported_methods() -> frozenset[str]:
    """The set of methods this layer has a payload schema for."""
    return frozenset(_METHOD_PAYLOAD_SCHEMA)


def validate_envelope(envelope: dict[str, Any]) -> EnvelopeError | None:
    """Validate a request envelope's own shape against ``request-envelope.json``.

    Covers the JSON-RPC shape, the ``params`` requireds and ``metadata``, with
    their formats. It does not look inside ``params.payload``.

    Args:
        envelope: The full request envelope dict.

    Returns:
        ``None`` when valid; an :class:`EnvelopeError` naming the first failure
        otherwise. (Returned, not raised, so the caller composes the response.)
    """
    envelope_validator = _validator_for("request-envelope.json")
    errors = sorted(envelope_validator.iter_errors(envelope), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        path = "/".join(str(p) for p in first.absolute_path) or "<root>"
        return EnvelopeError(f"envelope invalid at {path}: {first.message}")
    return None


def validate_payload(method: str, envelope: dict[str, Any]) -> EnvelopeError | None:
    """Validate ``params.payload`` against the payload schema of *method*.

    Args:
        method: The JSON-RPC method name.
        envelope: The full request envelope dict.

    Returns:
        ``None`` when valid, or when *method* has no payload schema (a
        ``protocols/*`` or unknown method, which the server answers by policy);
        an :class:`EnvelopeError` naming the first failure otherwise.
    """
    relpath = _METHOD_PAYLOAD_SCHEMA.get(method)
    if relpath is None:
        return None
    payload = envelope.get("params", {}).get("payload", {})
    payload_validator = _validator_for(relpath)
    payload_errors = sorted(payload_validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
    if payload_errors:
        first = payload_errors[0]
        path = "/".join(str(p) for p in first.absolute_path) or "payload"
        return EnvelopeError(f"payload invalid at {path}: {first.message}")
    return None


def validate(method: str, envelope: dict[str, Any]) -> EnvelopeError | None:
    """Validate a request envelope, then its payload for *method*.

    Args:
        method: The JSON-RPC method name.
        envelope: The full request envelope dict.

    Returns:
        ``None`` when valid; an :class:`EnvelopeError` naming the first failure
        otherwise.
    """
    return validate_envelope(envelope) or validate_payload(method, envelope)
