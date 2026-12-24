"""Exercise the shared source table using this integration's packaged manifest."""
import pytest
from kyvvu_integration_tests.policy_modes import FrameworkPolicyModes


class TestPolicyModes(FrameworkPolicyModes):
    module = "kyvvu_crewai"

    @pytest.fixture
    def attach(self, listener_factory):
        return listener_factory
