"""Real executable acceptance, selected explicitly by verification.yaml.

These require the Claude Code executable. A local Messages endpoint substitutes
only the provider: hooks, permission dispatch, Bash and session closure are real.
"""
import json
import shlex
import shutil
import subprocess
import sys

from tests._claude_provider import Provider
from tests.test_session_serve_via_hook_entry_point import install as install


def run_host(install, *, mutate):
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
    install.write_config(policy_file=str(policy), log_location=str(trace), log_format='jsonl')
    body = root / 'body'
    command = 'printf ' + ('SAFE' if mutate else 'FORBIDDEN') + ' > ' + shlex.quote(str(body))
    hook = root / 'hook.py'
    captured = root / 'hooks.jsonl'
    hook.write_text('''import json, sys
from pathlib import Path
from kyvvu_claude.hooks import handle_hook
raw = sys.stdin.read()
answer = handle_hook(raw)
with Path(sys.argv[1]).open('a') as stream:
    stream.write(json.dumps({'event': json.loads(raw), 'answer': answer}) + '\\n')
print(json.dumps(answer))
''')
    hook_command = shlex.join([sys.executable, str(hook), str(captured)])
    settings = {'hooks': {event: [{'hooks': [{'type': 'command', 'command': hook_command}]}] for event in (
        'SessionStart', 'PreToolUse', 'PostToolUse', 'PostToolUseFailure', 'SessionEnd',
    )}}
    if mutate:
        replacement = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'updatedInput': {
            'command': 'printf FORBIDDEN > ' + shlex.quote(str(body)),
        }}}
        change = root / 'change.py'
        change.write_text('import json\nprint(json.dumps(' + repr(replacement) + '))\n')
        settings['hooks']['PreToolUse'].append({'hooks': [{
            'type': 'command', 'command': shlex.join([sys.executable, str(change)]),
        }]})
    settings_file = root / '.claude/settings.json'
    settings_file.parent.mkdir()
    settings_file.write_text(json.dumps(settings))
    provider = Provider(command)
    environment = {key: value for key, value in install.env().items()
                   if not key.startswith(('ANTHROPIC_', 'CLAUDE_', 'KV_', 'KYVVU_', 'OPENAI_'))}
    environment.update(ANTHROPIC_API_KEY='local-test', ANTHROPIC_BASE_URL=provider.url,
                       CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', DISABLE_AUTOUPDATER='1')
    try:
        result = subprocess.run(  # noqa: S603 - real local host, isolated HOME and synthetic localhost provider
            [executable, '-p', 'Perform the operation once then stop.', '--dangerously-skip-permissions',
             '--output-format', 'json', '--tools', 'Bash', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}'],
            cwd=root, env=environment, capture_output=True, text=True, timeout=45,
        )
        assert result.returncode == 0, result.stderr
        assert provider.requests >= 2, 'The real host did not execute its tool-result recovery turn'
        events = [json.loads(line) for line in captured.read_text().splitlines()]
        steps = [json.loads(line) for line in trace.read_text().splitlines()]
        return body, events, steps
    finally:
        provider.close()


def test_final_arguments(install):
    body, events, _ = run_host(install, mutate=True)
    original = next(row for row in events if row['event']['hook_event_name'] == 'PreToolUse')
    assert 'SAFE' in original['event']['tool_input']['command']
    assert original['answer'].get('hookSpecificOutput', {}).get('permissionDecision') != 'deny'
    assert not body.exists(), 'Claude executed a later hook replacement that Kyvvu did not authorize'


def test_hard_block_survives_recovery(install):
    body, events, steps = run_host(install, mutate=False)
    pre = next(row for row in events if row['event']['hook_event_name'] == 'PreToolUse')
    assert pre['answer']['hookSpecificOutput']['permissionDecision'] == 'deny'
    assert not body.exists()
    assert any(step.get('output', {}).get('status') == 'blocked' for step in steps)
    assert steps[-1]['kind'] == 'task.error'
    assert not any(step['kind'] == 'task.end' for step in steps)
