# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Schemas for the decorator integration.

The v0.05 vocabulary types (ActionKind, Verb, Behavior, EvalContext, EvalResult,
PolicyResult, Action) are re-exported from the kyvvu_engine public interface.
Agent-registration helpers (Environment, RiskClassification,
AgentRegistrationPayload) live here because they are decorator integration concerns that
the engine does not own.

All twelve step types live in the ``step.*`` namespace. Four of them mark task
boundaries (``task.start``, ``task.end``, ``task.error``,
``task.idle``); the other eight describe what an agent does inside a task.
``TASK_BOUNDARY_KINDS`` names the four, for callers that need to tell them
apart. Policies match a behavior on its ``kind``.

Typical usage:
    from kyvvu.schemas import (
        ActionKind, Verb,
        Environment, RiskClassification, AgentRegistrationPayload,
    )

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Dict, List, Optional

from kyvvu_engine import (  # noqa: F401 — re-exported for callers
    TASK_BOUNDARY_KINDS,
    Action,
    ActionKind,
    Behavior,
    EvalContext,
    EvalResult,
    PolicyLoadState,
    PolicyResult,
    PolicySourceKind,
    PolicyStatus,
    Verb,
)
from pydantic import BaseModel, ConfigDict

from kyvvu.exceptions import KyvvuValidationError

__all__ = [
    # v0.05 vocabulary (from kyvvu_engine)
    "ActionKind",
    "Verb",
    "TASK_BOUNDARY_KINDS",
    "Behavior",
    "EvalContext",
    "EvalResult",
    "PolicyResult",
    "Action",
    # Policy load state — what is, and is not, being enforced
    "PolicyStatus",
    "PolicyLoadState",
    "PolicySourceKind",
    # Agent-registration helpers (decorator integration only)
    "Environment",
    "RiskClassification",
    "AgentRegistrationPayload",
]


class Environment(str, Enum):
    """Deployment environment.

    A ``(str, Enum)`` so members compare equal to their string value
    (``Environment.PRODUCTION == "production"``) and serialise as the bare
    string via ``json.dumps``. All values are lowercase to match the API.

    Attributes:
        DEVELOPMENT: Development / testing environment.
        QA: Quality assurance environment.
        STAGING: Pre-production staging environment.
        PRODUCTION: Live production environment.
    """

    DEVELOPMENT = "development"
    QA = "qa"
    STAGING = "staging"
    PRODUCTION = "production"

    @classmethod
    def all(cls) -> List[str]:
        """Return all valid environment value strings.

        Returns:
            List of valid environment values (plain ``str``).
        """
        return [m.value for m in cls]

    @classmethod
    def is_valid(cls, environment: str) -> bool:
        """Return True if the environment string is a known value.

        Accepts either a plain string or an :class:`Environment` member
        (members compare equal to their value).

        Args:
            environment: Value to check.

        Returns:
            True if known, False otherwise.
        """
        return environment in cls.all()


class RiskClassification(str, Enum):
    """EU AI Act risk tier (Article 6).

    A ``(str, Enum)`` so members compare equal to their string value
    (``RiskClassification.HIGH == "high"``). All values are lowercase to
    match the API.

    Attributes:
        HIGH: High-risk AI systems (e.g. hiring, credit scoring).
        LIMITED: Limited-risk systems (e.g. chatbots).
        MINIMAL: Minimal-risk systems (e.g. spam filters).
        UNACCEPTABLE: Prohibited systems.
        UNCLASSIFIED: Not yet classified (default).
    """

    HIGH = "high"
    LIMITED = "limited"
    MINIMAL = "minimal"
    UNACCEPTABLE = "unacceptable"
    UNCLASSIFIED = "unclassified"

    @classmethod
    def all(cls) -> List[str]:
        """Return all valid risk classification value strings.

        Ordered ``minimal, limited, high, unacceptable, unclassified`` to
        preserve the historical ordering used in validation error messages.

        Returns:
            List of valid risk classification values (plain ``str``).
        """
        return [
            cls.MINIMAL.value,
            cls.LIMITED.value,
            cls.HIGH.value,
            cls.UNACCEPTABLE.value,
            cls.UNCLASSIFIED.value,
        ]

    @classmethod
    def is_valid(cls, classification: str) -> bool:
        """Return True if the classification string is a known value.

        Accepts either a plain string or a :class:`RiskClassification`
        member.

        Args:
            classification: Value to check.

        Returns:
            True if known, False otherwise.
        """
        return classification in cls.all()


class AgentRegistrationPayload(BaseModel):
    """Schema for the POST /api/v1/agents request body.

    A Pydantic v2 model. Validation is **deferred**: construction is lenient
    (so an invalid value can be inspected) and :meth:`validate` enforces the
    rules, raising :class:`~kyvvu.exceptions.KyvvuValidationError` — preserving
    the historical construct-then-validate contract.

    Attributes:
        agent_key: Unique agent identifier (required).
        name: Human-readable display name.
        purpose: Description of what the agent does.
        owner_id: Owner contact string.
        risk_classification: EU AI Act risk tier (use RiskClassification).
        maintainer_id: Maintainer contact (defaults to owner_id).
        environment: Deployment environment (use Environment).
        declared_tools: List of tool/step names this agent may invoke.
        metadata: Extra key-value pairs stored with the agent.
        description: Free-text description of the agent.
        store_metadata: When True, descriptive fields (name/purpose/owner_id/
            maintainer_id/metadata) are stored in Kyvvu's cloud. When False
            (default), only the opaque agent ID and operational fields are
            stored server-side.

    Example:
        payload = AgentRegistrationPayload(
            agent_key="support-bot",
            name="Customer Support Agent",
            environment=Environment.PRODUCTION,
            risk_classification=RiskClassification.HIGH,
        )
        payload.validate()
        data = payload.to_dict()
    """

    # use_enum_values keeps enum fields as their plain string value, so
    # to_dict() output stays byte-identical to the pre-port shape (important
    # for canonical_hash() / on-disk registration-cache stability).
    model_config = ConfigDict(use_enum_values=True)

    agent_key: str
    name: Optional[str] = None
    purpose: Optional[str] = None
    owner_id: Optional[str] = None
    risk_classification: Optional[str] = None
    maintainer_id: Optional[str] = None
    environment: str = Environment.PRODUCTION.value
    declared_tools: Optional[List[str]] = None
    metadata: Optional[Dict[str, Any]] = None
    description: Optional[str] = None
    store_metadata: bool = False

    def model_post_init(self, __context: Any) -> None:
        """Apply historical defaults: maintainer_id ← owner_id, metadata ← {}."""
        if self.maintainer_id is None and self.owner_id is not None:
            self.maintainer_id = self.owner_id
        if self.metadata is None:
            self.metadata = {}

    def validate(self) -> None:  # type: ignore[override]  # intentional: deferred domain validation, not Pydantic's classmethod
        """Validate the payload before sending to the API.

        Raises:
            KyvvuValidationError: If agent_key is empty, or environment /
                risk_classification is not a known value.
        """
        if not self.agent_key:
            raise KyvvuValidationError("agent_key is required")
        if self.risk_classification and not RiskClassification.is_valid(
            self.risk_classification
        ):
            raise KyvvuValidationError(
                f"Invalid risk_classification: '{self.risk_classification}'. "
                f"Must be one of: {', '.join(RiskClassification.all())}"
            )
        if not Environment.is_valid(self.environment):
            raise KyvvuValidationError(
                f"Invalid environment: '{self.environment}'. "
                f"Must be one of: {', '.join(Environment.all())}"
            )

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a JSON-serialisable dict for the API request.

        The key set and ordering match the pre-Pydantic implementation
        exactly (including ``declared_tools`` only when set) so the canonical
        hash and request body remain stable.

        Returns:
            Dict representation suitable for POST /api/v1/agents.
        """
        d: Dict[str, Any] = {
            "agent_key": self.agent_key,
            "name": self.name,
            "purpose": self.purpose,
            "owner_id": self.owner_id,
            "risk_classification": self.risk_classification,
            "maintainer_id": self.maintainer_id,
            "environment": self.environment,
            "metadata": self.metadata,
            "description": self.description,
            "store_metadata": self.store_metadata,
        }
        if self.declared_tools is not None:
            d["declared_tools"] = self.declared_tools
        return d

    def canonical_hash(self) -> str:
        """Compute a deterministic SHA-256 hash of this payload.

        Uses compact, sorted JSON serialisation for stability across
        Python versions and dict orderings.

        Returns:
            Hash string in ``"sha256:<hex>"`` format.
        """
        encoded = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode()
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
