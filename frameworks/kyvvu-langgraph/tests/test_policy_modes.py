"""Exercise the shared source table using this integration's packaged manifest."""
from kyvvu_integration_tests.policy_modes import FrameworkPolicyModes


class TestPolicyModes(FrameworkPolicyModes):
    module = "kyvvu_langgraph"
