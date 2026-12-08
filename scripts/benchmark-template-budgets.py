"""Measure deterministic mapping work on packaged fixtures and large inputs.

Run from the repository root with uv run --no-sync python scripts/benchmark-template-budgets.py.
Work is expression operations + regex VM transitions + expanded result bytes.
"""
from pathlib import Path
from time import perf_counter

import yaml
from kyvvu_templates import BehaviorTemplate, limits

root = Path(__file__).resolve().parents[1]
paths = sorted([*root.glob('harnesses/*/*/templates/*.template.yaml'),
                *root.glob('frameworks/*/*/templates/*.template.yaml')])
for path in paths:
    template = BehaviorTemplate.from_path(path)
    cases = yaml.safe_load((path.parents[2] / 'events/captured.yaml').read_text())['cases']
    contexts = [(case['id'], case['context']) for case in cases]
    if path.stem == 'claude-code.template':
        contexts += [
            ('70000-command', {'tool_name': 'Bash', 'tool_input': {'command': 'a' * 70000}}),
            ('70000-secret-path', {'tool_name': 'Read', 'tool_input': {'file_path': 'a' * 70000 + '.env'}}),
        ]
    if path.stem == 'acs.template':
        contexts += [('1001-arguments', {'method': 'steps/toolCallRequest', 'payload': {
            'tool': {'name': 'custom'}, 'arguments': {
                **{f'k{i}': {'value': 'x' * 100} for i in range(1000)},
                'command': {'value': 'echo unsafe'},
            },
        }})]
    contexts += [('1MiB-history', {**contexts[0][1], 'messages': [{'role': 'user', 'content': 'x' * 1048576}]})]
    rows = []
    start = perf_counter()
    for name, context in contexts:
        with limits.event_budget() as budget:
            template.match(context)
        work = budget.operations + budget.regex_steps + budget.allocations
        rows.append((work / max(1, budget.input_size), name, budget.input_size, work,
                     budget.regex_steps, budget.allocations))
        assert work <= budget.work_limit
    history = next(row for row in rows if row[1] == '1MiB-history')
    print(f'{path.stem}: 1MiB-history bytes={history[2]} work={history[3]}', flush=True)
    ratio, name, size, work, regex, allocations = max(rows)
    print(f'{path.stem}: cases={len(contexts)} worst={name} bytes={size} work={work} '
          f'regex={regex} allocations={allocations} units/byte={ratio:.2f} '
          f'seconds={perf_counter() - start:.3f}', flush=True)
