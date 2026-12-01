# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Kyvvu Python client: instrument an agent and evaluate its actions with the Kyvvu engine.

Documentation: https://docs.kyvvu.com/
"""
from kyvvu.__version__ import __version__
from kyvvu.core import Kyvvu, get_current_task_id
from kyvvu.exceptions import (
    GateDenied,
    KyvvuAPIError,
    KyvvuBlockedError,
    KyvvuConfigError,
    KyvvuError,
    KyvvuKeyRevokedError,
    KyvvuRateLimitError,
    KyvvuTimeoutError,
    KyvvuValidationError,
    PolicyLoadError,
    KyvvuClientUpgradeRequired,
    TaskClosedError,
    TaskStateError,
)
from kyvvu_engine import StaleCause, load_manifest_policies, register_client
from kyvvu_templates import BehaviorTemplate
from kyvvu.logging import setup_logging
from kyvvu.schemas import (
    TASK_BOUNDARY_KINDS,
    Action,
    ActionKind,
    Behavior,
    Environment,
    EvalContext,
    EvalResult,
    PolicyLoadState,
    PolicyResult,
    PolicySourceKind,
    PolicyStatus,
    RiskClassification,
    Verb,
)
from kyvvu.templates import default_template
from kyvvu.integrations._base import FrameworkAdapter

__all__ = [
    "__version__",
    # Core
    "Kyvvu",
    "FrameworkAdapter",
    "get_current_task_id",
    "setup_logging",
    "default_template",
    "BehaviorTemplate",
    # Exceptions
    "KyvvuError",
    "KyvvuAPIError",
    "KyvvuBlockedError",
    "GateDenied",
    "PolicyLoadError",
    "KyvvuClientUpgradeRequired",
    "TaskStateError",
    "TaskClosedError",
    "KyvvuConfigError",
    "KyvvuKeyRevokedError",
    "KyvvuRateLimitError",
    "KyvvuTimeoutError",
    "KyvvuValidationError",
    # v0.05 vocabulary
    "ActionKind",
    "TASK_BOUNDARY_KINDS",
    "Verb",
    "Behavior",
    "EvalContext",
    "EvalResult",
    "PolicyResult",
    "Action",
    # Policy load state (#441)
    "PolicyStatus",
    "PolicyLoadState",
    "PolicySourceKind",
    # Client/platform compatibility (#791)
    "StaleCause",
    "register_client",
    # Offline policy source: a manifest of your own
    "load_manifest_policies",
    # Agent-registration helpers
    "Environment",
    "RiskClassification",
]
