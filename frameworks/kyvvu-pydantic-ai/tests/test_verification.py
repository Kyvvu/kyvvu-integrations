"""Native policy-source and exported-trace acceptance evidence."""
from importlib.resources import files
import inspect
from pathlib import Path
import urllib.error
import urllib.request

import pytest
from kyvvu_engine import PlatformClient
from kyvvu_engine.io.disk_cache import write_disk_cache
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from kyvvu_pydantic_ai import Config, KyvvuCapability
from test_denials import forbidden_value_policy


def host(capability, executed, tool='forbidden'):
    async def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart(tool, {'value': 'forbidden'}, tool_call_id='call')])

    agent = Agent(FunctionModel(model_fn), capabilities=[capability])

    @agent.tool_plain(name=tool)
    async def forbidden(value: str) -> str:
        executed.append(value)
        return value

    return agent


@pytest.mark.parametrize('outcome', ['local', 'live', 'empty', 'unreachable', 'cached', 'cached_empty'])
def test_policy_sources_enforce_in_real_host(tmp_path, monkeypatch, outcome):
    from unittest.mock import patch
    from kyvvu_engine import KyvvuBlockedError

    cache = tmp_path / 'cache.json'
    manifest = Path(__file__).parent / 'manifests/test.yaml'
    if outcome in {'cached', 'cached_empty'}:
        write_disk_cache(str(cache), [] if outcome == 'cached_empty' else [forbidden_value_policy()])

    def fetch(*args, **kwargs):
        if outcome in {'unreachable', 'cached', 'cached_empty'}:
            raise urllib.error.URLError('local test outage')
        return ([] if outcome == 'empty' else [forbidden_value_policy()]), 'source-agent', ''

    monkeypatch.setattr(PlatformClient, '_fetch_policy_pages', fetch)
    monkeypatch.setenv('KV_POLICY_CACHE_PATH', str(cache))
    monkeypatch.setenv('KV_LOG_LOCATION', 'none')
    monkeypatch.setenv('KV_INCIDENT_LOCATION', 'none')
    monkeypatch.delenv('KV_POLICY_FILE', raising=False)
    capability = KyvvuCapability(
        policy_file=str(manifest) if outcome == 'local' else None,
        config=Config(api_key='' if outcome == 'local' else 'test-key',
                      api_url='https://platform.invalid', agent_key='source-agent'),
    )
    runner = capability.runner
    executed = []
    try:
        agent = host(capability, executed)
        if outcome == 'local':
            with pytest.raises(KyvvuBlockedError):
                agent.run_sync('go')
        else:
            assert runner.settings.policies is None
            assert not runner.settings.policy_file
            with patch('importlib.resources.files', side_effect=AssertionError('example fallback loaded')):
                if outcome == 'unreachable':
                    with pytest.raises(KyvvuBlockedError, match='no_policies_available'):
                        agent.run_sync('go')
                elif outcome in {'live', 'cached'}:
                    with pytest.raises(KyvvuBlockedError):
                        agent.run_sync('go')
                else:
                    assert agent.run_sync('go').output == 'done'
        assert executed == (['forbidden'] if outcome in {'empty', 'cached_empty'} else [])
        status = runner.ensure_policies()
        assert status.load_state.value == {
            'local': 'enforcing', 'live': 'enforcing', 'empty': 'none_configured',
            'unreachable': 'unavailable', 'cached': 'stale_cache', 'cached_empty': 'stale_cache',
        }[outcome]
    finally:
        capability.close()


@pytest.mark.parametrize('full', [False, True])
@pytest.mark.parametrize('denied', [False, True])
def test_engine_exports_real_host_trace(monkeypatch, tmp_path, full, denied):
    import importlib.util
    from pathlib import Path
    from kyvvu_integration_tests.engine_source import engine_source

    source = engine_source(Path(__file__).resolve().parents[3]) / 'conformance/trace_privacy.py'
    spec = importlib.util.spec_from_file_location('pydantic_ai_trace_platform', source)
    assert spec is not None and spec.loader is not None
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    AGENT_ID, MARKER, TracePlatform = helpers.AGENT_ID, helpers.MARKER, helpers.TracePlatform

    callers = []
    urlopen = urllib.request.urlopen

    def transport(*args, **kwargs):
        frame = inspect.currentframe().f_back
        callers.append(frame.f_globals['__name__'])
        return urlopen(*args, **kwargs)

    monkeypatch.setattr(urllib.request, 'urlopen', transport)
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, full)
        if denied:
            policy = forbidden_value_policy()
            policy['params']['condition']['params']['values'] = [MARKER]
            platform.policies = [policy]
        capability = KyvvuCapability(config=Config(api_url=platform.url, agent_key='lookup-key'))
        executed = []
        agent = host(capability, executed)
        # A private tool argument/output must be handled only by engine privacy.
        @agent.tool_plain
        async def private_tool(value: str) -> str:
            executed.append(value)
            return value

        async def model_fn(messages, info):
            if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
                return ModelResponse(parts=[TextPart('done')])
            return ModelResponse(parts=[ToolCallPart('private_tool', {'value': MARKER}, tool_call_id='private')])

        try:
            with agent.override(model=FunctionModel(model_fn)):
                if denied:
                    from kyvvu_engine import KyvvuBlockedError
                    with pytest.raises(KyvvuBlockedError):
                        agent.run_sync('go')
                else:
                    agent.run_sync('go')
            assert executed == ([] if denied else [MARKER])
            assert capability.runner.flush()
            platform.assert_trace(
                full=full, evaluated=not denied,
                kinds=['task.start', 'step.model', 'step.resource', 'task.error'] if denied else
                      ['task.start', 'step.model', 'step.resource', 'step.model', 'task.end'],
            )
            # The pinned helper's evaluated=True assumes policies == [].
            # With a denying policy, check the actual metadata on EVERY step.
            if denied:
                steps = [step for batch in platform.batches for step in batch['steps']]
                for step in steps:
                    if step['kind'].startswith('step.'):
                        evaluation = step['meta']['kyvvu.eval']
                        blocked = step['kind'] == 'step.resource'
                        assert evaluation['action'] == ('block' if blocked else 'allow')
                        assert len(evaluation['policies']) == 1
                        policy_result = evaluation['policies'][0]
                        assert policy_result['name'] == policy['name']
                        assert policy_result['rule_type'] == policy['rule_type']
                        assert policy_result['severity'] == policy['severity']
                        assert policy_result['violated'] is blocked
            assert callers and all(c.startswith('kyvvu_engine.') for c in callers)
            assert all(batch['agent_id'] == AGENT_ID for batch in platform.batches)
        finally:
            capability.close()


@pytest.mark.parametrize('source', ['example', 'environment', 'argument'])
def test_local_manifest_order(tmp_path, monkeypatch, caplog, source):
    mine, other = (tmp_path / name for name in ('mine.yaml', 'other.yaml'))
    for path in (mine, other):
        path.write_text('name: Mine\npolicies: []\n')
    monkeypatch.delenv('KV_API_KEY', raising=False)
    monkeypatch.delenv('KV_POLICY_FILE', raising=False)
    monkeypatch.setenv('KV_LOG_LOCATION', 'none')
    if source != 'example':
        monkeypatch.setenv('KV_POLICY_FILE', str(mine if source == 'environment' else other))
    capability = KyvvuCapability(policy_file=str(mine) if source == 'argument' else None)
    try:
        example = files('kyvvu_pydantic_ai') / 'manifests/example.yaml'
        assert capability.runner.settings.policy_file == str(example if source == 'example' else mine)
        warnings = [r.getMessage() for r in caplog.records if 'No manifest is set' in r.getMessage()]
        assert len(warnings) == (source == 'example')
    finally:
        capability.close()


def test_the_example_is_enforced_without_any_setting(monkeypatch, caplog):
    from pydantic_ai.exceptions import UserError

    monkeypatch.delenv('KV_API_KEY', raising=False)
    monkeypatch.delenv('KV_POLICY_FILE', raising=False)
    monkeypatch.setenv('KV_LOG_LOCATION', 'none')
    capability = KyvvuCapability()
    executed = []
    try:
        for _ in range(2):
            # Deleting needs an approval, and this agent has no output type to ask for one.
            with pytest.raises(UserError, match='DeferredToolRequests'):
                host(capability, executed, 'delete_customer').run_sync('go')
        assert executed == []
        assert len([r for r in caplog.records if 'No manifest is set' in r.getMessage()]) == 1
    finally:
        capability.close()
