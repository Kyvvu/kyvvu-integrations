"""Run real Pydantic AI function tools locally, without credentials or network."""
from importlib.resources import files

from kyvvu_engine import KyvvuBlockedError, KyvvuRunner
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from kyvvu_pydantic_ai import Config, KyvvuCapability


def run() -> list[str]:
    executed: list[str] = []
    runner = KyvvuRunner(
        api_key="", api_url="", log_location="none",
        policy_file=str(files('kyvvu_pydantic_ai') / 'manifests/example.yaml'),
    )
    capability = KyvvuCapability(runner=runner, config=Config(api_key=None))
    try:
        allowed = Agent(TestModel(), capabilities=[capability])

        @allowed.tool_plain
        def safe() -> str:
            executed.append('safe')
            return 'local result'

        allowed.run_sync('Call the local tool')
        print('ALLOWED: safe')
        denied = Agent(TestModel(), capabilities=[capability])

        @denied.tool_plain
        def forbidden() -> str:
            executed.append('forbidden')
            return 'must never run'

        try:
            denied.run_sync('Call the local tool')
        except KyvvuBlockedError:
            print('BLOCKED: forbidden before execution')
        else:
            raise AssertionError('Expected a policy block')
        return executed
    finally:
        runner.stop()


if __name__ == '__main__':
    run()
