# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Custom exceptions for the decorator integration.

This module defines all custom exceptions used throughout the decorator integration.
All exceptions inherit from KyvvuError for easy exception handling.
``KyvvuBlockedError``, ``PolicyLoadError``, ``TaskStateError`` and
``TaskClosedError`` are re-exported from the engine so that callers can import
all exception types from a single module. The last two are raised by the
engine's runner when a write reaches a task it does not have open.

Typical usage example::

    from kyvvu.exceptions import (
        KyvvuBlockedError,
        KyvvuAPIError,
        KyvvuConfigError,
    )

    try:
        kv = Kyvvu(api_key="KvKey-...")
        kv.register_agent(name="my-agent")
    except KyvvuConfigError as e:
        print(f"Configuration error: {e}")
    except KyvvuBlockedError as e:
        print(f"Step blocked by policy: {e}")
    except KyvvuAPIError as e:
        print(f"API error (status {e.status_code}): {e}")
    except KyvvuError as e:
        print(f"Kyvvu error: {e}")

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from typing import Optional

from kyvvu_engine import PolicyLoadError  # noqa: F401 — re-export
from kyvvu_engine import KyvvuClientUpgradeRequired  # noqa: F401 — re-export
from kyvvu_engine import KyvvuBlockedError  # noqa: F401 — re-export
from kyvvu_engine import TaskClosedError, TaskStateError  # noqa: F401 — re-export

__all__ = [
    "KyvvuError",
    "KyvvuAPIError",
    "KyvvuConfigError",
    "KyvvuValidationError",
    "KyvvuKeyRevokedError",
    "KyvvuRateLimitError",
    "KyvvuTimeoutError",
    "KyvvuBlockedError",
    "PolicyLoadError",
    "KyvvuClientUpgradeRequired",
    "TaskStateError",
    "TaskClosedError",
    "GateDenied",
]


class KyvvuError(Exception):
    """Base exception for all decorator integration errors.

    All decorator integration exceptions inherit from this class, allowing you to catch
    all Kyvvu-related errors with a single except clause.

    Example::

        try:
            kv.register_agent(name="my-agent")
        except KyvvuError as e:
            print(f"Kyvvu error occurred: {e}")
    """

    pass


class KyvvuAPIError(KyvvuError):
    """Raised when API request fails.

    This exception is raised for HTTP errors, connection failures,
    and other API-related issues.

    Attributes:
        message: Error message describing what went wrong.
        status_code: HTTP status code if applicable (None for connection errors).
        response: API response body if available (None for connection errors).

    Example::

        try:
            kv.register_agent(name="my-agent")
        except KyvvuAPIError as e:
            print(f"API error: {e}")
            if e.status_code:
                print(f"HTTP status: {e.status_code}")
    """

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        response: Optional[dict[str, object]] = None,
    ) -> None:
        """Initialize API error.

        Args:
            message: Error message.
            status_code: HTTP status code if applicable.
            response: API response body if available.
        """
        super().__init__(message)
        self.status_code = status_code
        self.response = response


class KyvvuConfigError(KyvvuError):
    """Raised when the decorator integration is misconfigured.

    This exception is raised for configuration issues such as:
    - Missing API key
    - Missing agent_id when a step is invoked
    - Conflicting identity-acquisition paths

    Example::

        try:
            kv = Kyvvu(api_key=None)
        except KyvvuConfigError as e:
            print(f"Configuration error: {e}")
    """

    pass


class KyvvuValidationError(KyvvuError):
    """Raised when data validation fails.

    This exception is raised when payload validation fails,
    such as invalid enum values or missing required fields.

    Example::

        from kyvvu.schemas import AgentRegistrationPayload

        try:
            payload = AgentRegistrationPayload(
                agent_key="my-agent",
                risk_classification="INVALID",
            )
            payload.validate()
        except KyvvuValidationError as e:
            print(f"Validation error: {e}")
    """

    pass


class KyvvuKeyRevokedError(KyvvuAPIError):
    """Raised when the API key has been disabled or revoked.

    This exception is ALWAYS raised regardless of settings --
    agents must halt immediately when their key is revoked or deleted.

    Attributes:
        message: Human-readable message including the reason from the API.
        status_code: Always 401.
        response: API response body if available.

    Example::

        try:
            kv.register_agent(name="my-agent")
        except KyvvuKeyRevokedError as e:
            print(f"Agent halted -- API key revoked: {e}")
    """

    def __init__(self, message: str, response: Optional[dict[str, object]] = None) -> None:
        """Initialize key revoked error.

        Args:
            message: Error message describing the revocation.
            response: API response body if available.
        """
        super().__init__(message, status_code=401, response=response)


class KyvvuRateLimitError(KyvvuAPIError):
    """Raised when rate limit is exceeded.

    This exception is raised when the API returns a 429 status code
    indicating that the rate limit has been exceeded.

    Attributes:
        message: Error message.
        retry_after: Number of seconds to wait before retrying (if provided by API).

    Example::

        import time

        try:
            kv.register_agent(name="my-agent")
        except KyvvuRateLimitError as e:
            if e.retry_after:
                time.sleep(e.retry_after)
    """

    def __init__(self, message: str, retry_after: Optional[int] = None) -> None:
        """Initialize rate limit error.

        Args:
            message: Error message.
            retry_after: Seconds to wait before retrying.
        """
        super().__init__(message, status_code=429)
        self.retry_after = retry_after


class KyvvuTimeoutError(KyvvuAPIError):
    """Raised when API request times out.

    This exception is raised when a request to the API exceeds the
    configured timeout value.

    Example::

        try:
            kv = Kyvvu(api_key="KvKey-...", timeout=5)
            kv.register_agent(name="my-agent")
        except KyvvuTimeoutError as e:
            print(f"Request timed out: {e}")
    """

    pass


class GateDenied(Exception):
    """Raised by a decorated ``step.gate`` function to deny.

    A gate decorated with ``@kv.step(kind="step.gate")`` passes when it
    returns normally and records ``output.decision = "pass"``. Raising
    ``GateDenied`` or another exception records ``"deny"`` and propagates.
    A function that only prints or returns "denied" records a pass.

    Deliberately **not** a :class:`KyvvuBlockedError` (nor a
    :class:`KyvvuError`): a block is a policy verdict on a step, a denial is
    the gate function's own decision, and ``except KyvvuBlockedError`` around
    a governed call must not swallow it.

    Example::

        @kv.step(kind="step.gate", properties={"kind": "human"})
        def human_approval(action: str) -> None:
            if not ask_human(action):
                raise GateDenied(f"{action} refused")
    """
