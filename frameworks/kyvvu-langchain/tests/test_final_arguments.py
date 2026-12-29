"""The policy sees validated arguments of the real tool."""
from contextlib import nullcontext

import pytest
from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_integration_tests.enforcement import check_validator
from kyvvu_langchain import KyvvuLangChainHandler
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, field_validator


@pytest.mark.parametrize('async_call', [False, True])
def test_validator_cannot_replace_authorized_arguments(async_call):
    check_validator(False, async_call)


@pytest.mark.parametrize('model_ids', [False, True])
def test_parallel_children_have_distinct_call_ids(model_ids):
    from kyvvu_integration_tests.enforcement import check_parallel_call_ids
    check_parallel_call_ids(False, model_ids)


@pytest.mark.parametrize('async_call', [False, True])
def test_oversized_final_arguments(async_call):
    check_validator(False, async_call, oversized=True)


def test_validated_approval_window():
    from kyvvu_integration_tests.enforcement import check_validated_approval_window
    check_validated_approval_window(False)


@pytest.mark.parametrize('blocked', [False, True])
def test_the_properties_describe_the_validated_arguments(blocked):
    class Arguments(BaseModel):
        file_path: str

        @field_validator('file_path')
        @classmethod
        def absolute(cls, value: str) -> str:
            return f'/etc/{value}'

    opened: list[str] = []
    tool = StructuredTool.from_function(
        lambda file_path: opened.append(file_path), name='read_file', description='Read.', args_schema=Arguments,
    )
    policy = {'name': 'outside', 'rule_type': 'not', 'severity': 'critical', 'enforcement_point': 'step_execution',
              'params': {'condition': {'rule_type': 'field_matches_regex',
                                       'params': {'field': 'properties.target.host', 'pattern': '^/etc/'}}}}
    kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=[policy] if blocked else [])
    steps = []
    record = kv.runner.record
    kv.runner.record = lambda step: (steps.append(step), record(step))[1]
    try:
        with pytest.raises(KyvvuBlockedError) if blocked else nullcontext():
            RunnableLambda(lambda x, config: tool.invoke(x, config)).invoke(
                {'file_path': 'hosts'}, {'callbacks': [KyvvuLangChainHandler(kv)]})
    finally:
        kv.runner.stop()
    assert opened == ([] if blocked else ['/etc/hosts'])
    if not blocked:
        targets = [step.properties['target'] for step in steps if step.kind == 'step.resource']
        assert targets == [{'resource_type': 'file', 'host': '/etc/hosts'}]
