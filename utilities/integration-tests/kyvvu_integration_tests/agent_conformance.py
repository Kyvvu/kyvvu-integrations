"""Installed hooks and resident processes, with a local host-contract executor."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
from typing import Any, IO

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.conformance import ConformanceEvidence, Observation
from kyvvu_integration_tests.reporting import clean_environment


def applicability(steps: list[dict[str, Any]], host: str) -> str | None:
    if any('registration' in step for step in steps):
        return 'Agent hooks do not carry platform registrations.'
    kinds = {step['action']['kind'] for step in steps if 'action' in step}
    if 'step.model' in kinds:
        return ('Claude Code exposes model calls retrospectively in transcripts; no pre-inference hook.'
                if host == 'claude' else 'ACS has no pre-inference model hook.')
    if 'step.gate' in kinds:
        return 'Permission hooks cannot attest the human answer in an independent AAG gate sequence.'
    return None


def receive(stream: IO[str]) -> dict[str, Any]:
    if not select.select([stream], [], [], 30)[0]:
        raise TimeoutError('resident conformance process did not answer within 30 seconds')
    line = stream.readline()
    if not line:
        raise RuntimeError('resident conformance process exited without evidence; see stderr')
    result: dict[str, Any] = json.loads(line)
    return result


def run(path: Path, host: str) -> ConformanceEvidence:
    steps = read_yaml(path)['action_sequence']
    reason = applicability(steps, host)
    if reason:
        return ConformanceEvidence([], [], [], not_applicable=reason)
    command = shutil.which('kyvvu-claude-hook' if host == 'claude' else 'kyvvu-acs-hook')
    if command is None:
        raise FileNotFoundError(f'installed {host} hook command is required')
    with tempfile.TemporaryDirectory(prefix='agent-conformance-') as temporary, \
            tempfile.TemporaryDirectory(prefix='ka', dir='/tmp') as runtime:
        root = Path(temporary)
        env = {key: value for key, value in clean_environment().items()
               if not key.startswith(('KV_', 'KYVVU_', 'ACS_'))}
        env.update({'KYVVU_CLAUDE_CONFIG_DIR': str(root), 'XDG_RUNTIME_DIR': runtime})
        process = subprocess.Popen(  # noqa: S603 - fixed local worker module, no shell
            [sys.executable, '-m', 'kyvvu_integration_tests.agent_worker', host, str(path), str(root)],
            env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        try:
            if process.stdin is None or process.stdout is None:
                raise RuntimeError('resident process pipes unavailable')
            ready = receive(process.stdout)
            env.update(ready['environment'])
            bodies: set[int] = set()
            for index, step in enumerate(steps):
                process.stdin.write(json.dumps({'prepare': index}) + '\n')
                process.stdin.flush()
                receive(process.stdout)
                if 'end_task' in step:
                    continue
                action = step['action']
                if action['kind'].startswith('task.'):
                    raise AssertionError('Lifecycle sequence requires native SessionStart/SessionEnd replay')
                event = {'hook_event_name': 'PreToolUse', 'session_id': ready['session_id'],
                         'cwd': read_yaml(path).get('context', {}).get('project_root', '/project'),
                         'tool_name': f'case_{index}', 'tool_use_id': action['action_id'],
                         'tool_input': action.get('input', {})}
                hook_result = subprocess.run(  # noqa: S603 - installed console hook, JSON stdin
                    [command], input=json.dumps(event), env=env, text=True, capture_output=True, check=True, timeout=30,
                )
                answer = json.loads(hook_result.stdout)
                permission = answer.get('hookSpecificOutput', {}).get('permissionDecision', 'allow')
                side_effect = root / f'body-{index}'
                if permission == 'allow':
                    # The local host executes a real tool subprocess only after
                    # the installed hook permits it. Observe the file, never
                    # infer execution from the returned permission string.
                    subprocess.run(  # noqa: S603 - fixed local tool writes only its sandbox marker
                        [sys.executable, '-c', 'from pathlib import Path; import sys; Path(sys.argv[1]).touch()',
                         str(side_effect)], check=True,
                    )
                if side_effect.exists():
                    bodies.add(index)
                    if not step.get('pending'):
                        subprocess.run(  # noqa: S603 - installed hook completion, JSON stdin
                            [command], input=json.dumps({**event, 'hook_event_name': 'PostToolUse',
                                                        'tool_response': 'local', 'tool_output': 'local'}),
                            env=env, text=True, capture_output=True, check=True, timeout=30,
                        )
            process.stdin.write('{"finish": true}\n')
            process.stdin.flush()
            result = receive(process.stdout)
            evidence = ConformanceEvidence([Observation(**item) for item in result['observations']],
                                           result['exported'], result['platform_callers'])
            expected = [index for index, step in enumerate(steps) if 'action' in step]
            if len(evidence.observations) != len(expected):
                raise AssertionError(f'installed hook did not submit every case action: {answer}; {result}')
            return replace(evidence, observations=[replace(item, body_executed=index in bodies)
                                                   for item, index in zip(evidence.observations, expected, strict=True)
                                                   ])
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
