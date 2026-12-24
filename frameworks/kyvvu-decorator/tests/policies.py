"""The policies of tests/manifests/test.yaml."""
from pathlib import Path

from kyvvu_engine import load_manifest_policies


def load_test_policies():
    return load_manifest_policies(str(Path(__file__).parent / "manifests" / "test.yaml"))


TEST_POLICY_COUNT = len(load_test_policies())
