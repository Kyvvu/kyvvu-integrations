"""The manifest for tests that need policies, but not the shipped ones."""
from pathlib import Path

TEST_MANIFEST = Path(__file__).parent / "manifests" / "test.yaml"
