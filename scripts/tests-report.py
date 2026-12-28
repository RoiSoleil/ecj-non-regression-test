#!/usr/bin/env python3
import collections
import json
import pathlib
import re
import sys

plan = json.loads(pathlib.Path(sys.argv[1]).read_text())
found = {path.parent.name: json.loads(path.read_text()) for path in pathlib.Path(sys.argv[2]).rglob('verdict.json')}


def clean(text, length=200):
    return re.sub(r'[|`<>\r\n:]+', lambda m: ' ' if ':' not in m.group(0) else ':', str(text))[:length]


results = []
for job in plan['jobs']:
    result = found.get(job['name']) or {'verdict': 'excluded', 'reason': 'the job gave no result', 'runs': []}
    results.append({**result, 'name': job['name'], 'origin': job['origin'], 'jdk': job['jdk']})

by_verdict = collections.defaultdict(list)
for result in results:
    by_verdict[result['verdict']].append(result)
compared = [result for result in results if result['verdict'] != 'excluded']


def total(selection, key):
    return sum(result.get(key) or 0 for result in selection)


print(f'### Unit tests: javac against Merapi `{plan["merapi"][:12]}`\n')
print(f'{len(results)} projects planned, {len(compared)} compared, {total(compared, "compared")} tests executed on both sides '
      f'({total(compared, "failing_on_both")} of them fail on both).\n')
for origin in ('fixed', 'drawn'):
    part = [result for result in results if result['origin'] == origin]
    print(f'- {origin}: ' + ', '.join(f'{count} {name}' for name, count in collections.Counter(r['verdict'] for r in part).most_common()))
kinds = collections.Counter(test['kind'] for result in compared for test in result['stable'].values())
print(f'- tests that differ in three runs of each side: {dict(kinds) or 0}')
print(f'- unstable tests: {sum(len(result["unstable"]) for result in compared)}')
print(f'- class files on both sides: {sum(r["classes"]["shared"] for r in compared)}, '
      f'identical: {sum(r["classes"]["identical"] for r in compared)}, '
      f'only javac: {sum(r["classes"]["javac"] - r["classes"]["shared"] for r in compared)}, '
      f'only Merapi: {sum(r["classes"]["merapi"] - r["classes"]["shared"] for r in compared)}')
print('\n| Project | Sample | Verdict | Tests on both | Red on both | Differ | Unstable | Classes identical | Runs | Seconds |')
print('|---|---|---|---|---|---|---|---|---|---|')
for result in results:
    note = clean(result['reason']) + (' (partial: time limit)' if result.get('partial') else '')
    row = [result['name'], result['origin'], f'{result["verdict"]}{": " + note if note else ""}']
    if result['runs']:
        numbers = result['classes']
        row += [result['compared'], result['failing_on_both'], len(result['stable']) + len(result['unconfirmed']), len(result['unstable']),
                f'{numbers["identical"]}/{max(numbers["javac"], numbers["merapi"])}', len(result['runs']),
                ' / '.join(str(run['seconds']) for run in result['runs'] if run['run'] == 1)]
    else:
        row += [''] * 7
    print('| ' + ' | '.join(str(cell) for cell in row) + ' |')
for result in compared:
    for label, tests in (('differ', result['stable']), ('unconfirmed', result['unconfirmed'])):
        if tests:
            print(f'\n<details><summary>{result["name"]}: {len(tests)} {label}</summary>\n')
            for key, test in list(tests.items())[:50]:
                print(f'- {clean(key.replace("|", " "), 300)}: javac {clean(test["javac"])}, Merapi {clean(test["merapi"])}')
            print('\n</details>')
pathlib.Path(sys.argv[3]).write_text(json.dumps(results, indent=1))
