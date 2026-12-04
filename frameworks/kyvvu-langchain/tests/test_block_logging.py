"""Expected enforcement stays quiet; callback faults remain visible."""
import logging
import runpy
from pathlib import Path

import pytest
from langchain_core.callbacks.manager import handle_event

from kyvvu_langchain import KyvvuLangChainHandler


def test_offline_block_is_not_logged_as_callback_error(caplog):
    example = Path(__file__).resolve().parents[1] / 'examples/offline.py'
    with caplog.at_level(logging.WARNING):
        assert runpy.run_path(str(example))['run']() == ['read_record']
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_unexpected_callback_error_still_warns(caplog):
    class BrokenHandler(KyvvuLangChainHandler):
        def on_tool_start(self, *args, **kwargs):
            raise ValueError('unexpected callback fault')

    handler = object.__new__(BrokenHandler)
    with pytest.raises(ValueError, match='unexpected callback fault'):
        handle_event([handler], 'on_tool_start', None)
    assert 'unexpected callback fault' in caplog.text


def test_async_policy_block_is_not_logged_as_callback_error(caplog):
    import asyncio
    from importlib.resources import files

    from langchain_core.runnables import RunnableConfig, RunnableLambda
    from langchain_core.tools import tool
    from kyvvu import Kyvvu, KyvvuBlockedError

    executed = []

    @tool
    def forbidden() -> str:
        """A tool that the manifest must block."""
        executed.append('forbidden')
        return 'forbidden result'

    client = Kyvvu(
        api_key='', agent_id='async-block', log_location='none', declared_tools=['safe'],
        policy_file=str(files('kyvvu_langchain') / 'manifests/example.yaml'),
    )

    async def workflow(value: None, config: RunnableConfig) -> str:
        return await forbidden.ainvoke({}, config=config)

    async def invoke():
        with pytest.raises(KyvvuBlockedError):
            await RunnableLambda(workflow).ainvoke(None, config={'callbacks': [KyvvuLangChainHandler(client)]})

    try:
        with caplog.at_level(logging.WARNING):
            asyncio.run(invoke())
    finally:
        client.runner.stop()
    assert executed == []
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]
