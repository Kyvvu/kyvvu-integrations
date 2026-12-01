import importlib.util
from pathlib import Path

from kyvvu_integration_tests.suite import IntegrationTests
from kyvvu_pydantic_ai import Config, register
spec = importlib.util.spec_from_file_location('pydantic_ai_host_replay', Path(__file__).with_name('host.py'))
assert spec is not None and spec.loader is not None
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class TestIntegration(IntegrationTests):
    package = Path(__file__).resolve().parents[1]
    replay = staticmethod(host.replay)
    config = staticmethod(Config)
    register = staticmethod(register)
