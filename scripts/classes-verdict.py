#!/usr/bin/env python3
import collections
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
import tarfile

HERE = pathlib.Path(__file__).resolve().parent
PAIRS = 300


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


comparator, tests = load('classes-compare'), load('tests-verdict')


def run_of(directory, name):
    path = directory / f'{name}.json'
    return json.loads(path.read_text()) if path.exists() else None


def output_of(run, path):
    known = [output for output in run['arguments'] if path.startswith(output + '/')]
    if known:
        return max(known, key=len)
    match = re.match(r'(?:.*/)?(?:target/(?:test-)?classes|build/classes/[^/]+/[^/]+|out-java\.[^/]+)(?=/)', path)
    return match.group(0) if match else '.'


def compare_all(store, one, two, paths, run):
    first, second = comparator.Side(store / one), comparator.Side(store / two)
    result = {}
    for path in paths:
        try:
            result[path] = comparator.compare(first, second, output_of(run, path), path)
        except Exception as error:
            result[path] = [('not readable', f'{type(error).__name__}: {error}'[:300], '')], []
    return result


def compare(directory, store):
    javac, merapi = run_of(directory, 'javac-1'), run_of(directory, 'merapi-1')
    shared = sorted(javac['classes'].keys() & merapi['classes'].keys())
    changed = [path for path in shared if javac['classes'][path] != merapi['classes'][path]]
    compared = compare_all(store, 'javac-1', 'merapi-1', changed, javac)
    result = {'shared': len(shared), 'identical': len(shared) - len(changed),
              'normalized': {path: names for path, (found, names) in compared.items() if not found},
              'residual': {path: {'families': names, 'differences': found} for path, (found, names) in compared.items() if found},
              'only_javac': sorted(javac['classes'].keys() - merapi['classes'].keys()),
              'only_merapi': sorted(merapi['classes'].keys() - javac['classes'].keys())}
    (directory / 'comparison.json').write_text(json.dumps(result))
    return result


def verify(directory, store, work):
    comparison, javac, merapi = (json.loads((directory / name).read_text()) for name in ('comparison.json', 'javac-1.json', 'merapi-1.json'))
    results = {}
    for side, run in (('merapi', merapi), ('javac', javac)):
        lines, names = [], {}
        for path in comparison['residual']:
            output = output_of(run, path)
            relative = re.sub(r'^META-INF/versions/\d+/', '', path[len(output) + 1:] if output != '.' else path)
            name = relative[:-len('.class')].replace('/', '.')
            if name.endswith(('module-info', 'package-info')):
                continue
            position = path[len(output) + 1:len(path) - len(relative)] if output != '.' else ''
            entries = [f'{store}/{side}-1/{output}/{position}', f'{store}/{side}-1/{output}/']
            for listed in run['arguments'].get(output, []):
                for entry in listed:
                    entry = pathlib.Path(entry)
                    if entry.is_relative_to(run['root']):
                        entry = store / f'{side}-1' / entry.relative_to(run['root'])
                    entries.append(f'{entry}/' if entry.is_dir() or not entry.suffix else str(entry))
            names.setdefault((name, ':'.join(dict.fromkeys(entries))), []).append(path)
        listing = work / f'verify-{side}.txt'
        listing.write_text(''.join(f'{name}\t{entries}\n' for name, entries in names))
        try:
            found = subprocess.run(['java', '-Xmx2g', str(HERE / 'VerifyClasses.java'), str(listing)], capture_output=True, text=True, timeout=900).stdout
        except subprocess.TimeoutExpired:
            found = ''
        answers = collections.defaultdict(list)
        for line in found.splitlines():
            name, _, answer = line.partition('\t')
            answers[name].append(answer)
        for (name, _), paths in names.items():
            answer = answers[name].pop(0) if answers[name] else 'not loaded: no answer'
            for path in paths:
                results.setdefault(path, {})[side] = answer
    comparison['verified'] = results
    (directory / 'comparison.json').write_text(json.dumps(comparison))


def control(directory, store):
    comparison, javac, again = (json.loads((directory / name).read_text()) for name in ('comparison.json', 'javac-1.json', 'javac-2.json'))
    paths = [path for path in comparison['residual'] if path in again['classes'] and again['classes'][path] != javac['classes'][path]]
    unstable = {path: {(kind, str(member)) for kind, member, _ in found} for path, (found, _) in
                compare_all(store, 'javac-1', 'javac-2', paths, javac).items()}
    random = {}
    for path, moving in unstable.items():
        entry = comparison['residual'][path]
        left = [item for item in entry['differences'] if (item[0], str(item[1])) not in moving]
        if left:
            entry['differences'] = left
        else:
            random[path] = comparison['residual'].pop(path)
    numberless = lambda path: re.sub(r'\d+', '#', path)
    moving = {numberless(path) for path in javac['classes'].keys() ^ again['classes'].keys()}
    for side in ('only_javac', 'only_merapi'):
        random.update({path: side for path in comparison[side] if numberless(path) in moving})
        comparison[side] = [path for path in comparison[side] if numberless(path) not in moving]
    comparison.update(control=True, non_deterministic=sorted(random))
    (directory / 'comparison.json').write_text(json.dumps(comparison))


def signature(entry):
    return json.dumps(sorted({kind for kind, *_ in entry['differences']}))


def pack(directory, store):
    comparison = json.loads((directory / 'comparison.json').read_text())
    turns = collections.Counter()
    ranked = []
    for path, entry in comparison['residual'].items():
        turns[signature(entry)] += 1
        ranked.append((turns[signature(entry)], path))
    paths = [path for _, path in sorted(ranked)][:PAIRS]
    lonely = (comparison['only_javac'] + comparison['only_merapi'])[:PAIRS]
    comparison['pairs'] = len(paths)
    (directory / 'comparison.json').write_text(json.dumps(comparison))
    if paths or lonely:
        with tarfile.open(directory / 'pairs.tar.gz', 'w:gz') as archive:
            for side in ('javac', 'merapi'):
                for path in paths + lonely:
                    if (store / f'{side}-1' / path).is_file():
                        archive.add(store / f'{side}-1' / path, f'{side}/{path}')


def write(directory):
    status = directory / 'status'
    result = {'name': directory.name, 'verdict': 'excluded', 'reason': status.read_text().strip() if status.exists() else 'a side has no result'}
    javac, merapi = run_of(directory, 'javac-1'), run_of(directory, 'merapi-1')
    if (directory / 'comparison.json').exists() and javac and merapi:
        comparison = json.loads((directory / 'comparison.json').read_text())
        runs = {side: [run for number in (1, 2) if (run := run_of(directory, f'{side}-{number}'))] for side in ('javac', 'merapi')}
        if javac['maven']:
            problems = tests.proof(runs)
        else:
            problems = [] if merapi['invocations'] and not javac['invocations'] else ['Merapi was not started']
        if merapi['handed_over']:
            problems.insert(0, f'Merapi handed {merapi["handed_over"]} compilations over to javac')
        rejected = {path: answers for path, answers in comparison.get('verified', {}).items()
                    if path in comparison['residual'] and answers.get('merapi', '').startswith('rejected') and not answers.get('javac', '').startswith('rejected')}
        kinds = collections.Counter(kind for entry in comparison['residual'].values() for kind in {item[0] for item in entry['differences']})
        families = collections.Counter(name for names in comparison['normalized'].values() for name in names)
        beside = collections.Counter(name for entry in comparison['residual'].values() for name in entry['families'])
        builds = {side: 'time limit' if run['timeout'] else 'success' if run['code'] == 0 else 'failure' for side, run in (('javac', javac), ('merapi', merapi))}
        result = {'name': directory.name, 'reason': '', 'builds': builds, 'shared': comparison['shared'], 'identical': comparison['identical'],
                  'normalized': len(comparison['normalized']), 'families': families, 'families_beside': beside, 'kinds': kinds,
                  'residual': comparison['residual'], 'non_deterministic': comparison.get('non_deterministic', []),
                  'control': comparison.get('control', False), 'only_javac': comparison['only_javac'], 'only_merapi': comparison['only_merapi'],
                  'verified': collections.Counter(answers.get('merapi', '').partition(':')[0] for path, answers in comparison.get('verified', {}).items() if path in comparison['residual']),
                  'rejected': rejected, 'pairs': comparison.get('pairs', 0), 'proof': problems, 'handed_over': merapi['handed_over'],
                  'seconds': [run['seconds'] for side in runs.values() for run in side],
                  'errors': {'javac': javac['errors'][:3] + javac['compile_errors'][:5], 'merapi': merapi['errors'][:3] + merapi['compile_errors'][:5]}}
        if builds['javac'] != builds['merapi']:
            result.update(verdict='different build', reason=f'javac: {builds["javac"]}, Merapi: {builds["merapi"]}')
        elif not comparison['shared']:
            result.update(verdict='excluded', reason=f'no class file, builds: {builds["javac"]}')
        elif comparison['residual'] or comparison['only_javac'] or comparison['only_merapi']:
            result['verdict'] = 'different'
        elif problems:
            result.update(verdict='not proven', reason=problems[0])
        else:
            result['verdict'] = 'same'
    (directory / 'verdict.json').write_text(json.dumps(result))


if __name__ == '__main__':
    action, target = sys.argv[1], pathlib.Path(sys.argv[2])
    if action == 'write':
        write(target)
    elif action == 'compare':
        found = compare(target, pathlib.Path(sys.argv[3]))
        sys.exit(0 if found['residual'] or found['only_javac'] or found['only_merapi'] else 3)
    elif action == 'verify':
        verify(target, pathlib.Path(sys.argv[3]), pathlib.Path(sys.argv[4]))
    elif action == 'control':
        control(target, pathlib.Path(sys.argv[3]))
    elif action == 'pack':
        pack(target, pathlib.Path(sys.argv[3]))
    else:
        sys.exit(f'unknown action: {action}')
