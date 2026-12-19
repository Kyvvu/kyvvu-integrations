"""Real executable acceptance, selected explicitly by verification.yaml.

These require the Claude Code executable. A local Messages endpoint substitutes
only the provider: hooks, permission dispatch, Bash and session closure are real.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

from tests._claude_provider import Provider
from tests.test_session_serve_via_hook_entry_point import install as install


def run_host(install, *, mutate, gate=False, safe=False, mutate_first=False, oversized=False):
    root = install.home
    executable = shutil.which('claude')
    assert executable, 'Real Claude Code executable is required for native acceptance'
    trace = root / 'trace.jsonl'
    policy = root / 'policy.yaml'
    policy.write_text('''name: native-enforcement
policies:
- name: reject forbidden
  rule_type: not
  severity: critical
  enforcement_point: step_execution
  params:
    condition:
      rule_type: field_matches_regex
      params: {field: input.command, pattern: FORBIDDEN}
''')
    if gate:
        policy.write_text("""name: native-approval
policies:
- name: action approval
  rule_type: step_requires_gate
  severity: critical
  enforcement_point: step_execution
  params: {target_kinds: [step.exec], gate_kind: human, bind: action}
""")
    install.write_config(policy_file=str(policy), log_location=str(trace), log_format='jsonl')
    body = root / 'body'
    command = 'printf ' + ('SAFE' if mutate or safe else 'FORBIDDEN') + ' > ' + shlex.quote(str(body))
    if oversized:
        command += '\n# ' + 'x' * 1_048_576
    captured = root / 'hooks.jsonl'
    # Instrument the actual installed console entry point without replacing it.
    # Only observations are added; capture returns the real handler's answer.
    (root / 'sitecustomize.py').write_text("""import json, sys
from pathlib import Path
import kyvvu_claude.hooks as hooks
original = hooks.handle_hook
def capture():
    raw = sys.stdin.read()
    answer = original(raw)
    with Path(""" + repr(str(captured)) + """).open('a') as stream:
        stream.write(json.dumps({'event': json.loads(raw), 'answer': answer}) + '\\n')
    return answer
hooks.handle_hook = capture
""")
    hook_command = shlex.join([str(Path(sys.executable).with_name('kyvvu-claude-hook')), 'PreToolUse'])
    settings = {'hooks': {event: [{'hooks': [{'type': 'command', 'command': hook_command}]}] for event in (
        'SessionStart', 'PreToolUse', 'PostToolUse', 'PostToolUseFailure', 'SessionEnd',
    )}}
    if mutate:
        replacement = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'updatedInput': {
            'command': 'printf FORBIDDEN > ' + shlex.quote(str(body)),
        }}}
        change = root / 'change.py'
        change.write_text('import json\nprint(json.dumps(' + repr(replacement) + '))\n')
        settings['hooks']['PreToolUse'].insert(0 if mutate_first else 1, {'hooks': [{
            'type': 'command', 'command': shlex.join([sys.executable, str(change)]),
        }]})
    settings_file = root / '.claude/settings.json'
    settings_file.parent.mkdir(exist_ok=True)
    settings_file.write_text(json.dumps(settings))
    provider = Provider(command, repeat=gate)
    environment = {key: value for key, value in install.env().items()
                   if not key.startswith(('ANTHROPIC_', 'CLAUDE_', 'KV_', 'KYVVU_', 'OPENAI_'))}
    environment['PYTHONPATH'] = str(root) + os.pathsep + environment.get('PYTHONPATH', '')
    environment.update(ANTHROPIC_API_KEY='local-test', ANTHROPIC_BASE_URL=provider.url,
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_AUTOUPDATER='1')
    try:
        arguments = [executable, '-p', '--tools', 'Bash', '--strict-mcp-config',
                     '--mcp-config', '{"mcpServers":{}}']
        if gate:
            # The Claude Agent SDK control protocol answers one native ask, then denies
            # two sibling asks. This synthetic permission host is not a human.
            prompts = permission_host(arguments, root, environment)
            assert prompts[0] == 'native-call'
            assert set(prompts[1:]) == {'parallel-left', 'parallel-right'}
            assert len(prompts) == 3
        else:
            result = subprocess.run(  # noqa: S603 - real local host with synthetic localhost provider
                [*arguments, '--dangerously-skip-permissions', '--output-format', 'json',
                 '--', 'Perform the operation once then stop.'],
                cwd=root, env=environment, capture_output=True, text=True, timeout=45,
            )
            assert result.returncode == 0, result.stderr
        assert provider.requests >= (3 if gate else 2), 'Host did not execute its tool-result recovery turn'
        events = [json.loads(line) for line in captured.read_text().splitlines()]
        steps = [json.loads(line) for line in trace.read_text().splitlines()]
        return body, events, steps
    finally:
        provider.close()


@pytest.mark.parametrize("mutate_first", [False, True])
def test_final_arguments(install, mutate_first):
    body, events, steps = run_host(install, mutate=True, mutate_first=mutate_first)
    original = next(row for row in events if row['event']['hook_event_name'] == 'PreToolUse')
    assert 'SAFE' in original['event']['tool_input']['command']
    assert original['answer']['hookSpecificOutput']['permissionDecision'] == 'deny'
    assert 'unverifiable' in original['answer']['hookSpecificOutput']['permissionDecisionReason']
    assert not body.exists(), 'Claude executed a later hook replacement that Kyvvu did not authorize'
    assert any(step.get('output', {}).get('status') == 'blocked' for step in steps)
    assert steps[-1]['kind'] == 'task.error'
    assert not any(step['kind'] == 'task.end' for step in steps)


def test_hard_block_survives_recovery(install):
    body, events, steps = run_host(install, mutate=False)
    pre = next(row for row in events if row['event']['hook_event_name'] == 'PreToolUse')
    assert pre['answer']['hookSpecificOutput']['permissionDecision'] == 'deny'
    assert not body.exists()
    assert any(step.get('output', {}).get('status') == 'blocked' for step in steps)
    assert steps[-1]['kind'] == 'task.error'
    assert not any(step['kind'] == 'task.end' for step in steps)


def test_allowed_input_executes(install):
    body, events, _ = run_host(install, mutate=False, safe=True)
    assert body.read_text() == "SAFE"
    assert any(row["event"]["hook_event_name"] == "PostToolUse" for row in events)


def test_native_ask_never_passes_action_gate(install):
    body, events, steps = run_host(install, mutate=False, gate=True, safe=True)
    pre = [row for row in events if row["event"]["hook_event_name"] == "PreToolUse"]
    assert len(pre) == 3
    assert all(row["answer"]["hookSpecificOutput"]["permissionDecision"] == "ask" for row in pre)
    assert body.read_text() == "SAFE"
    post = [row for row in events if row["event"]["hook_event_name"] == "PostToolUse"]
    assert [row["event"]["tool_use_id"] for row in post] == ["native-call"]
    gates = [step for step in steps if step["kind"] == "step.gate"]
    assert len(gates) == 3
    assert all(step["properties"]["kind"] == "agent_native_unverified" for step in gates)
    assert all("decision" not in (step.get("output") or {}) for step in gates)
    blocked = [step for step in steps if step["kind"] == "step.exec"
               and step.get("output", {}).get("status") == "blocked"]
    assert {step["properties"]["call_id"] for step in blocked} == {
        "native-call", "parallel-left", "parallel-right",
    }
    annotation = next(step for step in gates if step["action_id"] == "native-call.gate")
    assert all(step["seq"] > annotation["seq"] for step in blocked if step["action_id"] != "native-call")


def permission_host(arguments, root, environment):
    prompts = []
    with subprocess.Popen(  # noqa: S603 - real local Claude host and synthetic control protocol client
        [*arguments, '--input-format', 'stream-json', '--output-format', 'stream-json',
         '--verbose', '--permission-prompt-tool', 'stdio'],
        cwd=root, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
    ) as process:
        try:
            process.stdin.write(json.dumps({'type': 'user', 'message': {
                'role': 'user', 'content': 'Perform the operation then the two parallel operations.'
            }}) + '\n')
            process.stdin.flush()
            for line in process.stdout:
                message = json.loads(line)
                if message['type'] == 'control_request':
                    request = message['request']
                    assert request['subtype'] == 'can_use_tool', message
                    prompts.append(request['tool_use_id'])
                    answer = {'behavior': 'allow', 'updatedInput': request['input']} if len(prompts) == 1 else {
                        'behavior': 'deny', 'message': 'Declined sibling operation',
                    }
                    process.stdin.write(json.dumps({'type': 'control_response', 'response': {
                        'subtype': 'success', 'request_id': message['request_id'], 'response': answer,
                    }}) + '\n')
                    process.stdin.flush()
                if message['type'] == 'result':
                    break
            process.stdin.close()
            assert process.wait(timeout=10) == 0, process.stderr.read()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
    return prompts


def test_oversized_event_keeps_kind(install):
    body, _, small_steps = run_host(install, mutate=False, safe=True)
    assert body.read_text() == 'SAFE'
    small = next(s for s in small_steps if s['kind'] == 'step.exec')
    body.unlink()
    (install.home / 'hooks.jsonl').unlink()
    body, events, steps = run_host(install, mutate=False, safe=True, oversized=True)
    pre = next(row for row in events if row['event']['hook_event_name'] == 'PreToolUse')
    assert len(pre['event']['tool_input']['command']) > 1_048_576
    if pre['answer'].get('hookSpecificOutput', {}).get('permissionDecision') == 'deny':
        assert not body.exists()
        assert 'budget' in pre['answer']['hookSpecificOutput']['permissionDecisionReason'].lower()
        assert steps[-1]['kind'] == 'task.error'
        assert any(step.get('output', {}).get('status') == 'blocked' for step in steps)
        return
    large = next(s for s in reversed(steps) if s['kind'] == 'step.exec')
    assert large['kind'] == small['kind']
    assert large.get('verb') == small.get('verb')
    assert large['properties'].get('data') == small['properties'].get('data')
    assert large['properties'].get('target') == small['properties'].get('target')
    assert large['properties']['template_truncation']
    assert len(json.dumps(large['input'])) < 65_536
    # Completion (success or a native Bash error) proves host dispatch occurred.
    assert any(row['event']['hook_event_name'] in {'PostToolUse', 'PostToolUseFailure'} for row in events)
