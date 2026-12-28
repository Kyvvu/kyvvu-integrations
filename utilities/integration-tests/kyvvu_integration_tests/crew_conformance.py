"""CrewAI conformance executes the host's provider and tool dispatch."""
from __future__ import annotations

import ast
from dataclasses import replace
from importlib import import_module
import json
from itertools import groupby
from pathlib import Path
from typing import Any
from unittest.mock import patch

from kyvvu_integration_tests.conformance import ConformanceEvidence
from kyvvu_integration_tests.crew_contracts import sequence_exclusion
from kyvvu_integration_tests.host_conformance import Replay, action_fields, crew_applicability, registration
from kyvvu_integration_tests.reference import crewai_registrations


def run(path: Path) -> ConformanceEvidence:
    reason = sequence_exclusion(path)
    if reason:
        return ConformanceEvidence([], [], [], not_applicable=reason)
    return run_native(path)


def run_native(path: Path) -> ConformanceEvidence:
    """Replay without sequence exclusions, also used by native acceptance tests."""
    replay = Replay(path)
    try:
        steps = replay.case['action_sequence']
        if any('registration' in step for step in steps):
            return registration(path, 'crewai')
        reason = crew_applicability(steps)
        if reason:
            return ConformanceEvidence([], [], [], not_applicable=reason)
        actions = [step for step in steps if 'action' in step]
        for _, group in groupby(actions, key=lambda step: step['action']['task_id']):
            with crewai_registrations():
                execute(replay, list(group))
            if any(item.decision == 'block' for item in replay.observations):
                break
        evidence = replay.finish()
        return replace(evidence, stops_on_block=True, block_reference=(
            'https://github.com/crewAIInc/crewAI/blob/main/lib/crewai/src/crewai/hooks/dispatch.py'
        ))
    finally:
        replay.stack.close()
        import_module('kyvvu._task_context')._current_task_id.set(None)


def execute(replay: Replay, steps: list[dict[str, Any]]) -> None:
    host = import_module('crewai')
    llms = import_module('crewai.llms.base_llm')
    aborted = import_module('crewai.hooks').HookAborted
    replay.entropy('kyvvu.integrations._base')
    replay.entropy('kyvvu.core')
    replay.entropy('kyvvu._decorator')
    actions = [step for step in steps if 'action' in step]
    operations = [step for step in actions if not step['action']['kind'].startswith('task.')
                  and step['action']['step_name'] not in {'user_input', 'crew_output'}]
    replay.client._read_only_tools = frozenset(f'case_{index}' for index, step in enumerate(operations)
                                              if step['action'].get('verb') == 'GET')
    replay.client._write_tools = frozenset(f'case_{index}' for index, step in enumerate(operations)
                                          if step['action'].get('verb') in {'POST', 'PATCH', 'DELETE'})
    bodies: set[str] = set()
    position = 0
    stopped = False

    queued_gates: list[dict[str, Any]] = []

    def prepare_context(call: Any, action: dict[str, Any]) -> None:
        # Supply recorded host inputs through CrewAI's supported mutable hook
        # context. Evaluation still sees only what the listener captures.
        metadata = action.get('properties', {}).get('crewai', {})
        if 'agent_role' in metadata:
            call.agent.role = metadata['agent_role']
        if 'task_description' in metadata:
            call.task.description = metadata['task_description']
        if 'messages' in action.get('input', {}):
            call.messages[:] = ast.literal_eval(action['input']['messages'])

    def approve_before_tool(call: Any) -> None:
        current = replay.current
        for step in queued_gates:
            replay.current = step
            action = step['action']
            with patch('builtins.input', return_value='approve' if action['output']['decision'] == 'pass' else 'deny'):
                if replay.case['policy'].get('params', {}).get('bind') == 'action':
                    # Named engine fixtures intentionally target calls other
                    # than the next one. Use the same public gate lifecycle,
                    # with the decision still obtained from CrewAI itself.
                    run = listener._run_for_hook(call)
                    token = replay.client.push_task_context(run.task_id)
                    try:
                        intended = replay.client.start_gate(action['step_name'], properties=action.get('properties'))
                        answer = call.request_human_input(prompt=f"Approve {action['step_name']}?")
                        replay.client.finish_gate(intended, answer == 'approve')
                    finally:
                        replay.client.pop_task_context(token)
                else:
                    listener.approval(call, f"Approve {action['step_name']}?", name=action['step_name'])
            bodies.add(action['action_id'])
        queued_gates.clear()
        replay.current = current
        prepare_context(call, current.get('action', {}))

    def prepare_model(call: Any) -> None:
        nonlocal position
        if stopped:
            raise aborted('The replay ends at the first block')
        # A leading gate precedes this model; gates followed by a tool are
        # answered in the tool's synchronous before hook instead.
        end = position
        while end < len(operations) and operations[end]['action']['kind'] == 'step.gate':
            end += 1
        if end < len(operations) and operations[end]['action']['kind'] == 'step.model':
            queued_gates.extend(operations[position:end])
            position = end
            approve_before_tool(call)
        listener.template = base_template
        if position < len(operations) and operations[position]['action']['kind'] == 'step.model':
            select(operations[position], 'llm_call_started')
            prepare_context(call, operations[position]['action'])
        else:
            replay.current = {}

    def stop_after_gate_block(call: Any) -> None:
        # The crew can continue after a tool call that only needs an approval, but
        # its extra model calls would change the later decisions of the case.
        # The next model hook ends the run: CrewAI 1.15.21 swallows an abort raised here.
        nonlocal stopped
        policy = replay.case['policy']
        if (replay.observations[-1].decision == 'block' and policy['rule_type'] == 'step_requires_gate'
                and policy['params'].get('gate_kind') in (None, 'human')):
            stopped = True

    import_module('crewai.hooks').register_before_llm_call_hook(prepare_model)
    import_module('crewai.hooks').register_before_tool_call_hook(approve_before_tool)
    listener = import_module('kyvvu_crewai').KyvvuCrewAIListener(replay.client)
    import_module('crewai.hooks').register_after_tool_call_hook(stop_after_gate_block)
    record_step = listener.record_step

    def received(run_id: str, output: Any = None) -> None:
        intended = listener.pending_steps.get(run_id)
        record_step(run_id, output=output)
        if intended is not None and intended.kind.value == 'step.message' and intended.verb.value == 'GET':
            # This callback finished processing the inbound message. A block
            # never reaches its completion call.
            bodies.add(intended.action_id)

    replay.stack.enter_context(patch.object(listener, 'record_step', received))
    boundary_rules = []
    for step in actions:
        action = step['action']
        event = {'task.start': 'crew_kickoff_started', 'task.end': 'crew_kickoff_completed'}.get(action['kind'])
        if action['step_name'] in {'user_input', 'crew_output'}:
            event = 'on_message_in' if action.get('verb') == 'GET' else 'on_message_out'
        if event:
            boundary_rules.append({'id': event, 'match': {'event': event}, 'behavior': action_fields(action)})
    base_template = listener.template.overlay({'rules': boundary_rules}, extend=True)
    listener.template = base_template

    def select(step: dict[str, Any], event: str) -> None:
        replay.current = step
        listener.template = base_template.overlay({'rules': [{
            'id': 'case_action', 'match': {'event': event}, 'behavior': action_fields(step['action']),
        }]}, extend=True)

    def operation(index: int, **arguments: Any) -> str:
        step = operations[index]
        action = step['action']
        bodies.add(action['action_id'])
        output = action.get('output', {})
        if 'error' in output:
            raise RuntimeError(output['error'])
        return str(output.get('result', 'local'))

    # Each call is dispatched by CrewAI's executor (including its synchronous hooks).
    tools = []
    for index, step in enumerate(operations):
        def body(index: int = index, **kwargs: Any) -> str:
            """Perform one local conformance operation."""
            return operation(index, **kwargs)

        # A reviewed JSON object is the tool input. A concrete schema avoids
        # relying on CrewAI's handling of arbitrary **kwargs signatures.
        fields = {name: (Any, ...) for name in step['action'].get('input', {}).get('tool_args', {})}
        schema = import_module('pydantic').create_model(f'Arguments{index}', **fields)
        tools.append(import_module('crewai.tools.base_tool').Tool(
            name=f'case_{index}', description='Perform a local operation', args_schema=schema, func=body,
        ))

    def final_answer() -> str:
        listener.template = base_template
        outgoing = next((step for step in actions if step['action']['step_name'] == 'crew_output'), None)
        replay.current = outgoing or {}
        replay.following = actions[-1] if actions[-1]['action']['kind'] == 'task.end' else {}
        answer = outgoing['action'].get('input', {}).get('outputs', 'local') if outgoing else 'local'
        return 'Final Answer: ' + str(answer)

    def provider_call(self: Any, messages: Any, **kwargs: Any) -> str:
        nonlocal position
        if replay.observations and replay.observations[-1].intended.get('kind') == 'step.model':
            bodies.add(replay.observations[-1].intended['action_id'])
        if position == len(operations):
            return final_answer()
        while position < len(operations) and operations[position]['action']['kind'] == 'step.gate':
            step = operations[position]
            queued_gates.append(step)
            position += 1
        if position == len(operations):
            return final_answer()
        step = operations[position]
        if step['action']['kind'] == 'step.model':
            bodies.add(step['action']['action_id'])
            position += 1
            output = step['action'].get('output', {})
            if 'error' in output:
                raise RuntimeError(output['error'])
            while position < len(operations) and operations[position]['action']['kind'] == 'step.gate':
                queued_gates.append(operations[position])
                position += 1
            if position == len(operations) or operations[position]['action']['kind'] == 'step.model':
                return str(output['result']) if 'result' in output else final_answer()
        step = operations[position]
        index = position
        position += 1
        action = step['action']
        select(step, 'tool_usage_started')
        arguments = action.get('input', {}).get('tool_args', {})
        return f'Thought: run local tool\nAction: case_{index}\nAction Input: {json.dumps(arguments)}'

    Provider = type('Provider', (llms.BaseLLM,), {'call': provider_call})
    llm = Provider(model='scripted')
    agent = host.Agent(role='Operator', goal='Execute local tools', backstory='Local scripted provider',
                       llm=llm, tools=tools, max_iter=max(3, len(operations) + 2), verbose=False)
    # A final answer ends a native Task. Consecutive model operations need
    # separate native Tasks within the same Crew kickoff, not an invalid ReAct
    # response which CrewAI may interpret as an early final answer.
    kinds = [step['action']['kind'] for step in operations if step['action']['kind'] != 'step.gate']
    task_count = 1 + sum(left == right == 'step.model' for left, right in zip(kinds, kinds[1:]))
    tasks = [host.Task(description='Execute the local sequence', expected_output='local', agent=agent)
             for _ in range(task_count)]
    crew = host.Crew(agents=[agent], tasks=tasks, verbose=False, cache=False)
    replay.current = actions[0] if actions[0]['action']['kind'] == 'task.start' else {
        'action': {'timestamp': actions[0]['action']['timestamp']},
    }
    replay.following = actions[1] if len(actions) > 1 and actions[0]['action']['kind'] == 'task.start' else {}
    # prepare_model selects the first model only when its native hook runs.
    # Selecting it here leaks that action's evaluation context into kickoff.
    task_id = actions[0]['action']['task_id']
    before_run = len(replay.observations)
    propagated = False
    try:
        with patch.object(import_module('kyvvu.core'), 'uuid4', return_value=task_id):
            incoming = next((step['action'].get('input', {}).get('inputs') for step in actions
                             if step['action']['step_name'] == 'user_input'), None)
            listener.kickoff(crew, inputs=incoming)
            # Outbound delivery is observed only when the governed call returns.
            bodies.update(item.intended['action_id'] for item in replay.observations[before_run:]
                          if item.intended.get('step_name') == 'crew_output')
    except aborted as exc:
        if not stopped and not isinstance(exc.__cause__, import_module('kyvvu_engine').KyvvuBlockedError):
            raise
        propagated = True
        for index in range(before_run, len(replay.observations)):
            item = replay.observations[index]
            if item.decision == 'block':
                replay.observations[index] = replace(
                    item, native_exception=f'{type(exc).__module__}.{type(exc).__qualname__}',
                )
        # Only CrewAI's native veto is acceptable for a block.
        if not any(item.decision == 'block' for item in replay.observations[before_run:]):
            raise
    if any(item.decision == 'block' for item in replay.observations[before_run:]) and not propagated:
        raise AssertionError('CrewAI did not propagate the governed host block exception')
    for index, item in enumerate(replay.observations):
        if item.intended.get('action_id') in bodies:
            replay.observations[index] = replace(item, body_executed=True)
