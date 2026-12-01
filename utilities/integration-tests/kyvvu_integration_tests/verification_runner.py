"""Pytest entry point combining a package's capture driver and verification path."""
import importlib.util
import os
from pathlib import Path

from kyvvu_integration_tests.verification import VerificationTests

package = Path(os.environ["KYVVU_STATUS_PACKAGE"])
spec = importlib.util.spec_from_file_location("status_contract", package / "tests/test_factory_contract.py")
if spec is None or spec.loader is None:
    raise ValueError("Cannot load the integration contract")
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)

TestVerification = type("TestVerification", (VerificationTests, contract.TestIntegration), {})
