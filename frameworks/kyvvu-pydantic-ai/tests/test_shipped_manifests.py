"""What the shipped example does with real Pydantic AI tools."""
from importlib.resources import files

import pytest
from kyvvu_engine import KyvvuRunner
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults
from pydantic_ai.models.test import TestModel

from kyvvu_pydantic_ai import Config, KyvvuCapability


@pytest.mark.parametrize(('name', 'needs_approval'), [
    ('read_customer', False), ('send_email', False), ('delete_customer', True), ('run_python_code', True),
    ('update_customer', False),
])
def test_the_example(name, needs_approval):
    ran = []
    runner = KyvvuRunner(api_key='', api_url='', log_location='none',
                         policy_file=str(files('kyvvu_pydantic_ai') / 'manifests/example.yaml'))
    agent = Agent(TestModel(), output_type=[str, DeferredToolRequests],
                  capabilities=[KyvvuCapability(runner=runner, config=Config(api_key=None))])

    def tool(value: str) -> str:
        ran.append(value)
        return 'done'

    agent.tool_plain(name=name)(tool)
    try:
        result = agent.run_sync('go')
        assert isinstance(result.output, DeferredToolRequests) == needs_approval
        assert bool(ran) != needs_approval
        if needs_approval:
            approvals = {call.tool_call_id: True for call in result.output.approvals}
            agent.run_sync(message_history=result.all_messages(),
                           deferred_tool_results=DeferredToolResults(approvals=approvals))
            assert ran
    finally:
        runner.stop()


def test_a_tool_with_python_objects_as_arguments_runs():
    """The template reads the arguments as text, also when they are no JSON values."""
    from datetime import date

    ran = []
    runner = KyvvuRunner(api_key='', api_url='', log_location='none', policies=[])
    agent = Agent(TestModel(), capabilities=[KyvvuCapability(runner=runner, config=Config(api_key=None))])

    @agent.tool_plain
    def get_orders(day: date) -> str:
        ran.append(day)
        return 'done'

    try:
        agent.run_sync('go')
        assert len(ran) == 1 and isinstance(ran[0], date)
    finally:
        runner.stop()
