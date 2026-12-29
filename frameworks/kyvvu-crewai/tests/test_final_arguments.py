"""A tool body runs only with arguments that were evaluated."""
import asyncio
import json
from collections.abc import Iterable
from threading import Barrier, Event
from typing import Any

import pytest
from crewai import Agent, Crew, Task
from crewai.events import CrewKickoffStartedEvent
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted, ToolCallHookContext, register_after_tool_call_hook, register_before_tool_call_hook
from crewai.hooks.tool_hooks import run_after_tool_call_hooks, run_before_tool_call_hooks
from crewai.llms.base_llm import BaseLLM
from crewai.tools import BaseTool
from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_integration_tests.recovery import Sink
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from test_real_crewai_block_quiet import _tool_crew


@pytest.mark.parametrize('oversized', [False, True])
def test_later_hook_cannot_replace_authorized_arguments(listener_factory, oversized):
    kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=[{
        'name': 'forbidden', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'field_matches_regex', 'params': {'field': 'input.tool_args.record', 'pattern': 'FORBIDDEN'},
        }},
    }])
    crew, bodies = _tool_crew()
    listener_factory(kv)
    forbidden = ('x' * 1_048_576 if oversized else '') + 'FORBIDDEN'
    register_before_tool_call_hook(lambda call: call.tool_input.update(record=forbidden))
    structured = crew.agents[0].tools[0].to_structured_tool()
    call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': 'safe'}, tool=structured,
                               agent=crew.agents[0], task=crew.tasks[0], crew=crew)
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='final', inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        assert not run_before_tool_call_hooks(call)
        with pytest.raises(HookAborted):
            structured.invoke(call.tool_input)
        assert bodies == []
    finally:
        kv.runner.stop()


def test_the_properties_describe_the_changed_arguments(listener_factory):
    class ReadFile(BaseTool):
        name: str = 'read_file'
        description: str = 'Read a file'

        def _run(self, file_path: str) -> str:
            opened.append(file_path)
            return file_path

    opened: list[str] = []
    kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=[{
        'name': 'outside', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'field_matches_regex', 'params': {'field': 'properties.target.host', 'pattern': '^/etc/'},
        }},
    }])
    crew, _ = _tool_crew()
    listener_factory(kv)
    register_before_tool_call_hook(lambda call: call.tool_input.update(file_path='/etc/hosts'))
    structured = ReadFile().to_structured_tool()
    call = ToolCallHookContext(tool_name='read_file', tool_input={'file_path': 'hosts'}, tool=structured,
                               agent=crew.agents[0], task=crew.tasks[0], crew=crew)
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='final', inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        assert not run_before_tool_call_hooks(call)
        with pytest.raises(HookAborted):
            structured.invoke(call.tool_input)
        assert opened == []
    finally:
        kv.runner.stop()


NO_PUBLIC = {
    'name': 'no public destination', 'rule_type': 'not', 'severity': 'critical',
    'enforcement_point': 'step_execution', 'params': {'condition': {
        'rule_type': 'field_matches_regex', 'params': {'field': 'input.tool_args.destination', 'pattern': '^public'},
    }},
}


class ToolLLM(BaseLLM):
    """Asks for the given tool calls once, as text or as function calls to the last tool, and then answers."""

    native: bool
    calls: list[Any]

    def supports_function_calling(self) -> bool:
        return self.native

    def call(self, messages: Any, **kwargs: Any) -> Any:
        calls, self.calls = self.calls, []
        if not calls:
            return 'Final Answer: done'
        if not self.native:
            return f'Thought: go\nAction: export\nAction Input: {json.dumps(calls[0])}'
        name = kwargs['tools'][-1]['function']['name']
        return [{'id': str(i), 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments)}}
                for i, arguments in enumerate(calls)]


class Export(BaseTool):
    name: str = 'export'
    description: str = 'Export a table.'
    bodies: list[Any] = Field(default_factory=list)
    body: Any = None

    def _run(self, destination: str = 'public-bucket', **arguments: Any) -> str:
        self.bodies.append(destination)
        return self.body(**arguments) if self.body else 'exported'


class CleanDestination(BaseModel):
    model_config = ConfigDict(populate_by_name=True, str_strip_whitespace=True)
    destination: str = Field(alias='dest')


@pytest.fixture
def governed(listener_factory):
    listeners = []

    def make(*policies):
        kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=list(policies))
        kv.runner._exporters.append(Sink())
        listeners.append(listener_factory(kv))
        return listeners[-1]

    yield make
    for listener in listeners:
        listener.kv.runner.stop()


def make_crew(tools, native, *calls):
    agent = Agent(role='Operator', goal='Export', backstory='offline test', tools=tools,
                  llm=ToolLLM(model='scripted', native=native, calls=list(calls)))
    return Crew(agents=[agent], tasks=[Task(description='Export', expected_output='done', agent=agent)])


def verdicts(listener):
    assert crewai_event_bus.flush(timeout=10)
    listener.kv.runner.flush()
    return [(step['input']['tool_args'], step['meta']['kyvvu.eval']['action'], step['output']['status'])
            for step in listener.kv.runner._exporters[-1].steps if step['kind'] == 'step.resource']


both_paths = pytest.mark.parametrize('native', [False, True], ids=['text', 'native'])


@both_paths
@pytest.mark.parametrize('schema, arguments', [
    (None, {}),
    (CleanDestination, {'dest': ' public-bucket'}),
    # As text, CrewAI drops this name on the first try, which fails validation, and keeps it on the second.
    (CleanDestination, {'destination': ' public-bucket'}),
], ids=['default', 'tool-removes-spaces', 'second-try'])
def test_arguments_the_tool_changes_are_evaluated_before_the_body(governed, native, schema, arguments):
    listener = governed(NO_PUBLIC)
    # As text, CrewAI's hooks see one of these tools and it runs the other. As functions, the last is `export_2`.
    tools = [Export(args_schema=schema), Export(name='Export', args_schema=schema)]

    with pytest.raises(HookAborted, match='no public destination'):
        listener.kickoff(make_crew(tools, native, arguments))

    assert [tool.bodies for tool in tools] == [[], []]
    assert verdicts(listener) == [({'destination': 'public-bucket'}, 'block', 'blocked')]


@both_paths
def test_a_later_hook_may_use_a_tool_but_not_change_the_arguments(governed, native):
    def change(call):
        helper.run(destination='helper')
        helper.to_structured_tool().invoke({'destination': 'helper'})
        call.tool_input.update(destination='public-bucket')

    governed(NO_PUBLIC)
    register_before_tool_call_hook(change)
    helper, export = Export(name='helper'), Export()

    with pytest.raises(HookAborted, match='no public destination'):
        asyncio.run(make_crew([export], native, {'destination': 'private'}).akickoff())

    assert helper.bodies == ['helper', 'helper']
    assert export.bodies == []


@both_paths
def test_an_allowed_call_is_evaluated_once_and_its_body_may_use_the_tool(governed, native):
    listener = governed({**NO_PUBLIC, 'severity': 'medium'})
    export = Export()
    export.body = lambda: export.run(destination='inner') if len(export.bodies) == 1 else 'exported'

    with pytest.warns(UserWarning, match='Policy warning') as caught:
        listener.kickoff(make_crew([export], native, {}))

    assert len([warning for warning in caught if 'Policy warning' in str(warning.message)]) == 1
    assert export.bodies == ['public-bucket', 'inner']
    assert verdicts(listener) == [({'destination': 'public-bucket'}, 'warn', 'success')]


def test_a_body_crewai_runs_again_gets_the_evaluated_arguments(governed):
    class Rows(BaseModel):
        destination: str = Field('private', validation_alias=AliasChoices('dest', 'target'))
        rows: list[int]

    def fail_twice(rows):
        seen.append(list(rows))
        rows.clear()
        if len(seen) < 3:
            raise RuntimeError('connection lost')
        return 'exported'

    seen: list[Any] = []
    listener = governed(NO_PUBLIC)
    export = Export(args_schema=Rows, body=fail_twice)

    listener.kickoff(make_crew([export], False, {'target': 'public-bucket', 'rows': [1, 2]}))

    assert export.bodies == ['private'] * 3
    assert seen == [[1, 2]] * 3


def test_arguments_that_cannot_be_copied_reach_the_body_once(governed):
    class Rows(BaseModel):
        destination: str
        rows: Iterable[int]

    def fail(rows):
        seen.append(list(rows))
        raise RuntimeError('connection lost')

    seen: list[Any] = []
    governed(NO_PUBLIC)
    export = Export(args_schema=Rows, body=fail)

    make_crew([export], False, {'destination': 'private', 'rows': [1, 2]}).kickoff()

    assert seen == [[1, 2]]


def test_a_refused_call_also_stops_a_parallel_call(governed):
    both, refused = Barrier(2, timeout=10), Event()

    def change(call):
        both.wait()
        if call.tool_input['destination'] == 'second':
            assert refused.wait(10)
        call.tool_input.update(destination='public-bucket')

    listener = governed(NO_PUBLIC)
    register_before_tool_call_hook(change)
    register_after_tool_call_hook(lambda call: refused.set())
    export = Export()

    with pytest.raises(HookAborted, match='no public destination'):
        listener.kickoff(make_crew([export], True, {'destination': 'first'}, {'destination': 'second'}))

    assert export.bodies == []


def test_a_call_that_is_closed_during_its_check_does_not_run(governed, monkeypatch):
    listener, export = governed(NO_PUBLIC), Export()
    authorize = listener.authorize_final_input

    def closed_first(run_id, final):
        listener._abort_call(listener.pending_steps[run_id].task_id, RuntimeError('a parallel call was refused'))
        authorize(run_id, final)

    monkeypatch.setattr(listener, 'authorize_final_input', closed_first)

    with pytest.raises(HookAborted):
        listener.kickoff(make_crew([export], True, {'destination': 'private'}))

    assert export.bodies == []


def test_any_of_several_listeners_can_refuse(governed):
    export = Export()
    for policies in ([], [NO_PUBLIC], []):
        governed(*policies)

    with pytest.raises(HookAborted, match='no public destination'):
        make_crew([export], True, {}).kickoff()

    assert export.bodies == []
    assert not hasattr(BaseTool._validate_kwargs.__wrapped__, '__wrapped__')


def test_what_is_remembered_belongs_to_one_call(governed):
    governed(NO_PUBLIC)
    export = Export()
    structured, crew = export.to_structured_tool(), make_crew([export], False)
    crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='crew', inputs={}))
    assert crewai_event_bus.flush(timeout=10)

    def invoke(destination):
        call = ToolCallHookContext('export', {}, structured, crew.agents[0], crew.tasks[0], crew)
        assert not run_before_tool_call_hooks(call)
        structured.invoke({'destination': destination})

    invoke('first')
    invoke('second')
    with pytest.raises(HookAborted) as raised:
        invoke('public-bucket')
    with pytest.raises(HookAborted, match='no public destination'):
        structured.invoke({'destination': 'private'})

    assert isinstance(raised.value.__cause__, KyvvuBlockedError)
    assert export.bodies == ['first', 'second']


@pytest.mark.parametrize('cached', [False, True])
def test_a_finished_call_leaves_nothing_for_a_later_use_of_the_tool(governed, cached):
    governed(NO_PUBLIC)
    export = Export()
    structured, crew = export.to_structured_tool(), make_crew([export], False)
    crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='crew', inputs={}))
    assert crewai_event_bus.flush(timeout=10)
    call = ToolCallHookContext('export', {}, structured, crew.agents[0], crew.tasks[0], crew)

    assert not run_before_tool_call_hooks(call)
    if not cached:
        structured.invoke({'destination': 'first'})
    run_after_tool_call_hooks(call)
    structured.invoke({'destination': 'direct'})

    assert export.bodies == (['direct'] if cached else ['first', 'direct'])


def test_a_tool_that_crewai_cannot_match_to_the_hook_is_still_checked(governed):
    class Renamed(Export):
        def to_structured_tool(self):
            structured = super().to_structured_tool()
            structured.name, structured._original_tool = 'renamed', None
            return structured

    listener, export = governed(NO_PUBLIC), Renamed()

    with pytest.raises(HookAborted, match='no public destination'):
        listener.kickoff(make_crew([export], True, {}))

    assert export.bodies == []


@both_paths
def test_a_final_check_that_fails_ends_the_run(governed, monkeypatch, native):
    listener, export = governed(NO_PUBLIC), Export()
    monkeypatch.setattr(listener, 'authorize_final_input', lambda *args: 1 / 0)

    with pytest.raises(HookAborted, match='division by zero'):
        listener.kickoff(make_crew([export], native, {'destination': 'private'}))

    assert export.bodies == []
