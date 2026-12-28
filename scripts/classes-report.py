#!/usr/bin/env python3
import collections
import json
import pathlib
import re
import sys

plan = json.loads(pathlib.Path(sys.argv[1]).read_text())
found = {path.parent.name: json.loads(path.read_text()) for path in pathlib.Path(sys.argv[2]).rglob('verdict.json')}
results = [found.get(name) or {'name': name, 'verdict': 'excluded', 'reason': 'the job gave no result'} for job in plan['jobs'] for name in job['projects']]


def clean(text, length=160):
    return re.sub(r'[|`<>\r\n]+', ' ', str(text)).replace('::', ':')[:length]


def total(key):
    return sum(result.get(key) or 0 for result in results)


compared = [result for result in results if result.get('shared')]
families, kinds, where, examples = collections.Counter(), collections.Counter(), collections.defaultdict(set), {}
signatures = collections.Counter()
for result in compared:
    families.update(result['families'])
    kinds.update(result['kinds'])
    for path, entry in result['residual'].items():
        signatures[' + '.join(sorted({item[0] for item in entry['differences']}))] += 1
        for kind, member, _ in entry['differences']:
            where[kind].add(result['name'])
            examples.setdefault(kind, f'{result["name"]} {path} {clean(member, 80)}')
residual = sum(len(result['residual']) for result in compared)
one_sided = sum(len(result['only_javac']) + len(result['only_merapi']) for result in compared)
print(f'### Class files: javac against Merapi `{plan["merapi"][:12]}`\n')
print(f'{len(results)} projects planned, {len(compared)} compared, {total("shared")} class files on both sides.\n')
print(f'- verdicts: {", ".join(f"{count} {name}" for name, count in collections.Counter(result["verdict"] for result in results).most_common())}')
print(f'- identical bytes: {total("identical")} ({100 * total("identical") / (total("shared") or 1):.3f} %)')
print(f'- different bytes, equal once normalized: {total("normalized")}')
print(f'- different with javac alone too (non-deterministic generation): {sum(len(result["non_deterministic"]) for result in compared)}')
print(f'- **different after the normalization: {residual}**, class files on one side only: {one_sided}')
print(f'- JVM verifier on them (Merapi side): {dict(sum((collections.Counter(result["verified"]) for result in compared), collections.Counter()))}, '
      f'rejected with Merapi only: {sum(len(result["rejected"]) for result in compared)}')
print(f'- compilations that Merapi handed over to javac: {total("handed_over")} in {sum(bool(result.get("handed_over")) for result in compared)} projects')
print('\n| Normalized family | Class files |\n|---|---|')
for name, count in families.most_common():
    print(f'| {name} | {count} |')
print('\n| Remaining difference | Class files | Projects | Example |\n|---|---|---|---|')
for name, count in kinds.most_common():
    print(f'| {clean(name)} | {count} | {len(where[name])} | {clean(examples.get(name, ""), 260)} |')
print('\n| Combination of remaining differences | Class files |\n|---|---|')
for name, count in signatures.most_common(40):
    print(f'| {clean(name, 300)} | {count} |')
print('\n| Project | Verdict | Class files | Identical | Normalized | Different | One side | Reason |\n|---|---|---|---|---|---|---|---|')
for result in sorted(results, key=lambda result: -len(result.get('residual') or [])):
    if result['verdict'] != 'same':
        print(f'| {result["name"]} | {result["verdict"]} | {result.get("shared", 0)} | {result.get("identical", 0)} | {result.get("normalized", 0)} | '
              f'{len(result.get("residual") or [])} | {len(result.get("only_javac") or []) + len(result.get("only_merapi") or [])} | {clean(result["reason"])} |')
rejected = [(result['name'], path, answers['merapi']) for result in compared for path, answers in result['rejected'].items()]
if rejected:
    print('\n#### Rejected by the JVM verifier with Merapi only\n')
    for name, path, answer in rejected[:100]:
        print(f'- {name} {clean(path)}: {clean(answer)}')
pathlib.Path(sys.argv[3]).write_text(json.dumps(results))
