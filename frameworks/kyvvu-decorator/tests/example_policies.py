"""Read the decorator example in tests."""
from importlib import resources
from kyvvu_engine import load_manifest_policies


def load_example_policies():
    return load_manifest_policies(str(resources.files("kyvvu") / "manifests" / "example.yaml"))


EXAMPLE_POLICY_COUNT = len(load_example_policies())
