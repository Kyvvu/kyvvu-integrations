"""Import engine conformance helpers from the reviewed engine source pin."""
from pathlib import Path

from kyvvu_integration_tests.engine_source import engine_source

__path__ = [str(engine_source(Path(__file__).resolve().parents[1]) / "conformance")]
