"""Run the installable factory contract against this integration."""
import os
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_integration_tests import reference, host_conformance
from typing import Any
from kyvvu import Kyvvu


def config(**kwargs: Any) -> Any:
    return Kyvvu(**kwargs)._settings


def register_agent(settings: Any) -> Any:
    return Kyvvu(settings=settings, framework="langchain").register_agent(name="Factory test")


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    conformance = staticmethod(host_conformance.callbacks)
    replay = staticmethod(reference.callbacks)
    config = staticmethod(config)
    register = staticmethod(register_agent)


def register_with_one_line(settings: Any) -> Any:
    """Register as ``KyvvuMiddleware()`` does after ``kyvvu connect`` wrote these settings."""
    from kyvvu_langchain.middleware import KyvvuMiddleware

    connected = {"KV_API_KEY": settings.api_key, "KV_API_URL": settings.api_url, "KV_AGENT_KEY": settings.agent_key}
    with patch.dict(os.environ, connected):
        return KyvvuMiddleware()


if find_spec("langchain"):
    class TestMiddleware(TestIntegration):
        """The same contract with the middleware's own registration and conformance replay.

        The capture evidence in ``events/`` records callback arguments, and the middleware hands
        the same callbacks to the same handler, so ``replay`` is the handler's.
        """

        conformance = staticmethod(host_conformance.middleware)
        register = staticmethod(register_with_one_line)
