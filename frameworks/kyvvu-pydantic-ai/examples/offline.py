"""Run real Pydantic AI function tools locally, without credentials or network."""
from importlib.resources import files

from kyvvu_engine import KyvvuRunner
from pydantic_ai import Agent, DeferredToolRequests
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
        def read_record() -> str:
            executed.append('read_record')
            return 'local result'

        allowed.run_sync('Call the local tool')
        print('ALLOWED: read_record')
        # Without DeferredToolRequests, Pydantic AI cannot hand the request for approval to you.
        gated = Agent(TestModel(), output_type=[str, DeferredToolRequests], capabilities=[capability])

        @gated.tool_plain
        def delete_record() -> str:
            executed.append('delete_record')
            return 'must never run'

        result = gated.run_sync('Call the local tool')
        if not isinstance(result.output, DeferredToolRequests):
            raise AssertionError('the example manifest must block deleting without an approval')
        print('BLOCKED: delete_record (body did not run)')
        return executed
    finally:
        runner.stop()


if __name__ == '__main__':
    run()
