"""Exercise the shared source table using this integration's packaged manifest."""
import pytest
from kyvvu_integration_tests.policy_modes import FrameworkPolicyModes

from kyvvu_langgraph import KyvvuLangGraphHandler


class TestPolicyModes(FrameworkPolicyModes):
    module = "kyvvu_langgraph"

    @pytest.fixture
    def attach(self):
        return KyvvuLangGraphHandler
