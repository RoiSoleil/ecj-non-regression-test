#!/usr/bin/env python3
import collections
import gzip
import json
import pathlib
import sys

EXECUTED = ('passed', 'failed', 'error', 'flaky')
SIDES = ('javac', 'merapi')
RUNS = 3


def read(directory):
    runs = {side: [] for side in SIDES}
    for side in SIDES:
        for path in sorted(directory.glob(f'{side}-[0-9].json.gz')):
            with gzip.open(path, 'rt', encoding='utf-8') as content:
                runs[side].append(json.load(content))
    return runs


def outcomes(run_list, key):
    values = []
    for run in run_list:
        value = run['tests'].get(key)
        if value is None and run['timeout']:
            continue
        values.append(tuple(value or ('absent',)))
    return values


def color(value):
    if any(status in ('failed', 'error') for status in value):
        return 'red'
    return 'green' if all(status == 'passed' for status in value) else 'other'


def compare(runs):
    stable, unstable, unconfirmed = {}, {}, {}
    for key in sorted({key for side in SIDES for run in runs[side] for key in run['tests']}):
        values = {side: outcomes(runs[side], key) for side in SIDES}
        if len({value for side in SIDES for value in values[side]}) <= 1:
            continue
        shown = {side: [','.join(value) for value in values[side]] for side in SIDES}
        if any(len(set(values[side])) > 1 for side in SIDES):
            unstable[key] = shown
        elif all(len(values[side]) >= RUNS for side in SIDES):
            colors = tuple(color(values[side][0]) for side in SIDES)
            kind = {('green', 'red'): 'fails only with Merapi', ('red', 'green'): 'fails only with javac'}.get(colors, 'other')
            stable[key] = {'kind': kind, **shown, 'messages': {
                side: next((run['messages'][key] for run in runs[side] if key in run['messages']), '') for side in SIDES}}
        else:
            unconfirmed[key] = shown
    return stable, unstable, unconfirmed


def counts(run):
    counter = collections.Counter(status for values in run['tests'].values() for status in values)
    return {'executed': sum(counter[status] for status in EXECUTED), **counter}


def common(first, second):
    both = failing = 0
    for key, values in first['tests'].items():
        other = second['tests'].get(key, [])
        left = [value for value in values if value in EXECUTED]
        right = [value for value in other if value in EXECUTED]
        both += min(len(left), len(right))
        failing += min(sum(value in ('failed', 'error') for value in left), sum(value in ('failed', 'error') for value in right))
    return both, failing


def proof(runs):
    problems = []
    for side, other in (SIDES, SIDES[::-1]):
        for run in runs[side]:
            name = f'{side} run {run["run"]}'
            if not run['compilations'].get(side):
                problems.append(f'{name}: no compilation by {side} in the log')
            strangers = sorted(set(run['compilations']) - {side})
            if strangers:
                problems.append(f'{name}: compilations by {", ".join(strangers)}')
            if run['other_compilers']:
                problems.append(f'{name}: other compilers: {", ".join(run["other_compilers"])}')
            if side == 'merapi' and run['javac_codegen']:
                problems.append(f'{name}: javac generated class files in the JVM of Maven')
            if side == 'merapi' and not run['merapi_loaded']:
                problems.append(f'{name}: the classes of Merapi were not loaded')
            if side == 'javac' and run['merapi_loaded']:
                problems.append(f'{name}: the classes of Merapi were loaded')
            if side == 'javac' and run['compilations'].get(side) and not run['javac_codegen']:
                problems.append(f'{name}: the code generator of javac was not seen')
    return problems


def classes(first, second):
    left, right = first['classes'], second['classes']
    shared = left.keys() & right.keys()
    return {'javac': len(left), 'merapi': len(right), 'shared': len(shared),
            'identical': sum(left[path] == right[path] for path in shared)}


def outline(run):
    return {key: run[key] for key in ('side', 'run', 'code', 'seconds', 'attempts', 'timeout', 'build', 'compilations',
                                      'sources', 'other_compilers', 'javac_codegen', 'merapi_loaded', 'errors', 'compile_errors')} \
        | {'counts': counts(run), 'modules': dict(collections.Counter(run['modules'].values()))}


def verdict(directory):
    status = directory / 'status'
    result = {'name': directory.name, 'reason': '', 'runs': []}
    runs = read(directory)
    if status.exists() or not all(runs.values()):
        reason = status.read_text().strip() if status.exists() else 'a side has no result'
        return {**result, 'verdict': 'excluded', 'reason': reason}
    stable, unstable, unconfirmed = compare(runs)
    first = [runs[side][0] for side in SIDES]
    both, failing = common(*first)
    result.update(runs=[outline(run) for side in SIDES for run in runs[side]], stable=stable, unstable=unstable,
                  unconfirmed=unconfirmed, compared=both, failing_on_both=failing, proof=proof(runs),
                  classes=classes(*first), partial=any(run['timeout'] for side in SIDES for run in runs[side]))
    module_states = {side: {json.dumps([run['modules'], run['build']], sort_keys=True) for run in runs[side] if not run['timeout']}
                     for side in SIDES}
    result['build_differs'] = all(len(states) == 1 for states in module_states.values()) \
        and module_states['javac'] != module_states['merapi']
    timeouts = {side: all(run['timeout'] for run in runs[side]) for side in SIDES}
    if stable or result['build_differs'] or (timeouts['merapi'] and not any(run['timeout'] for run in runs['javac'])):
        result['verdict'] = 'different'
        if timeouts['merapi'] and not timeouts['javac']:
            result['reason'] = 'only the Merapi side timed out'
        elif not stable:
            result['reason'] = 'the build ends differently'
    elif unconfirmed:
        result.update(verdict='unconfirmed', reason='differences without three runs of each side')
    elif not both:
        compile_errors = any(run['compile_errors'] for run in first)
        reason = 'time limit before the first test' if all(timeouts.values()) else \
            'the build fails before the tests with both compilers' if all(run['build'] == 'FAILURE' for run in first) else 'no test executed'
        result.update(verdict='excluded', reason=reason + (' (compile errors)' if compile_errors else ''))
    elif result['proof']:
        result.update(verdict='not proven', reason=result['proof'][0])
    else:
        result['verdict'] = 'same'
    return result


def needs_rerun(directory):
    runs = read(directory)
    if not all(runs.values()):
        return False
    first = [runs[side][0] for side in SIDES]
    if any(compare(runs)):
        return True
    states = [(run['modules'], run['build'], run['timeout']) for run in first]
    return states[0] != states[1]


def differing_classes(directory):
    runs = read(directory)
    left, right = (runs[side][0]['classes'] for side in SIDES)
    return sorted(path for path in left.keys() | right.keys() if left.get(path) != right.get(path))


if __name__ == '__main__':
    action, target = sys.argv[1], pathlib.Path(sys.argv[2])
    if action == 'needs-rerun':
        sys.exit(0 if needs_rerun(target) else 1)
    elif action == 'differing-classes':
        print('\n'.join(differing_classes(target)))
    elif action == 'write':
        (target / 'verdict.json').write_text(json.dumps(verdict(target), indent=1))
    else:
        sys.exit(f'unknown action: {action}')
