"""Implement replay, config and register, then inherit the shared suite.

See the factory README and the reference integrations' test_factory_contract.py.
"""
from kyvvu_integration_tests.suite import IntegrationTests as IntegrationTests

# class TestIntegration(IntegrationTests):
#     package = Path(__file__).resolve().parents[1]
#     replay = staticmethod(replay)
#     config = staticmethod(config)
#     register = staticmethod(register)
