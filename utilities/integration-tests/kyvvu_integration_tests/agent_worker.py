"""Resident conformance process using the installed sidecar/Guardian applications.

The control pipe selects fixture inputs and freezes generated identity/time.
Hook requests cross the actual socket and application authentication boundary.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from importlib import import_module
import json
import os
from pathlib import Path
import socket
import secrets
import sys
import threading
import time
from typing import Any
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from kyvvu_integration_tests.host_conformance import Replay, action_fields


def reply(value: Any) -> None:
    print(json.dumps(value), flush=True)


def main() -> None:
    host, source, directory = sys.argv[1:]
    root = Path(directory)
    replay = Replay(Path(source), runner_only=True)
    uvicorn = import_module('uvicorn')
    template_type = import_module('kyvvu_templates').BehaviorTemplate
    session_id = str(uuid5(NAMESPACE_URL, str(root)))
    capture = template_type.capture

    def timed_capture(template: Any, context: Any, **kwargs: Any) -> Any:
        action = replay.current.get('action', {})
        if action and (context.get('tool_name') or context.get('method', '').endswith('toolCallRequest')):
            kwargs['timestamp'] = datetime.fromisoformat(action['timestamp'].replace('Z', '+00:00'))
            kwargs['action_id'] = action['action_id']
        return capture(template, context, **kwargs)

    replay.stack.enter_context(patch.object(template_type, 'capture', timed_capture))
    guardian: Any = None
    if host == 'claude':
        cfg = import_module('kyvvu_claude.config')
        template_path = root / 'template.yaml'
        import yaml
        template_path.write_text(yaml.safe_dump({'format_version': 2, 'rules': [
            {'id': f'case_{index}', 'match': {'tool_name': f'case_{index}'},
             'behavior': action_fields(step['action'])}
            for index, step in enumerate(replay.case['action_sequence']) if 'action' in step
        ]}))
        cfg.save(cfg.Config(agent_id='agent', enforce=True, api_key='', api_url='', log_location='none',
                            template_file=str(template_path)), root)
        token = secrets.token_urlsafe(32)
        app = replay.runner.create_app(token=token, policies=[], api_key='', api_url='',
                                       log_location='none')
        app.state.kyvvu_runner.stop()
        app.state.kyvvu_runner = replay.runner
        import_module('kyvvu_claude.serve_events').install(app)
        paths = import_module('kyvvu_claude.serve_process')._paths(root, session_id)
        paths.socket.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        paths.pid.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        paths.pid.write_text(str(os.getpid()))
        paths.token.write_text(token)
        paths.token.chmod(0o600)
        lifecycle = import_module('kyvvu_claude.serve_lifecycle')
        lifecycle.write(paths.lifecycle, dict(session_id=session_id, state='running',
                                              generation=secrets.token_hex(16), owner='conformance-worker',
                                              process=lifecycle.process_identity(os.getpid())))
        config = uvicorn.Config(app, uds=str(paths.socket), log_level='error')
        environment = {'KYVVU_CLAUDE_CONFIG_DIR': str(root)}
    else:
        guardian_module = import_module('kyvvu_acs.guardian')
        guardian = guardian_module.KyvvuGuardian(replay.runner, agent_id='agent')
        context_factory = guardian._context

        def context(agent_id: str, task_id: str) -> Any:
            return context_factory(agent_id, task_id).model_copy(update={
                **replay.case.get('context', {}), **replay.current.get('context', {}),
            })

        replay.stack.enter_context(patch.object(guardian, '_context', context))
        wire_server = import_module('kyvvu_acs.acs.server')
        hook_type = wire_server.Hook

        def frozen_hook(**kwargs: Any) -> Any:
            action = replay.current.get('action', {})
            if action:
                kwargs['timestamp'] = action['timestamp']
                if kwargs['method'].endswith('toolCallRequest'):
                    kwargs['request_id'] = action['action_id']
                elif kwargs['method'].endswith('toolCallResult'):
                    kwargs['payload']['request_id_ref'] = action['action_id']
            return hook_type(**kwargs)

        replay.stack.enter_context(patch.object(wire_server, 'Hook', frozen_hook))
        app = import_module('kyvvu_acs.acs.server').create_app(
            guardian, import_module('kyvvu_acs.acs.config').WireConfig(allow_unsigned=True, log_root=root),
        )
        # Reserve the listener before handing it to uvicorn, avoiding a port race.
        listener = replay.stack.enter_context(socket.socket())
        listener.bind(('127.0.0.1', 0))
        config = uvicorn.Config(app, log_level='error')
        environment = {'ACS_GUARDIAN_URL': f'http://127.0.0.1:{listener.getsockname()[1]}/acs', 'ACS_AGENT_ID': 'agent'}
    server = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: server.run(sockets=[listener] if host == 'acs' else None), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                raise RuntimeError('resident application failed to start')
            time.sleep(0.01)
        reply({'environment': environment, 'session_id': session_id})
        states: dict[str, Any] = {}
        for line in sys.stdin:
            command = json.loads(line)
            if command.get('finish'):
                reply(asdict(replay.finish()))
                break
            step = replay.case['action_sequence'][command['prepare']]
            replay.current = step
            if 'end_task' in step:
                replay.runner.end_task(step['end_task'], 'agent')
            else:
                action = step['action']
                task_id = action['task_id']
                if not replay.runner.is_task_open(task_id):
                    replay.runner.restore_task(task_id, 'agent')
                if host == 'claude':
                    session = import_module('kyvvu_claude.session')
                    with session.mutate_session(session_id, root) as state:
                        state.task_id = task_id
                else:
                    if task_id not in states:
                        states[task_id] = guardian_module._TaskState(task_id, 'agent', open=True)
                    guardian._tasks[session_id] = states[task_id]
                    guardian._template = import_module('kyvvu_acs.mapping').load_acs_template().overlay({'rules': [{
                        'id': 'case_action', 'match': {'method': 'toolCallRequest'},
                        'behavior': action_fields(action),
                    }]}, extend=True)
            reply({'prepared': True})
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        replay.stack.close()
        if host == 'claude':
            paths.socket.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
