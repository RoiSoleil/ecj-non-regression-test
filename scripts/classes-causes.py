#!/usr/bin/env python3
import collections
import json
import pathlib
import re
import sys

BEHAVIOUR, REFLECTION, NEUTRAL = 'may change the behaviour', 'visible by reflection', 'no effect expected'
CAUSES = [
    ('not loaded by the JVM', BEHAVIOUR), ('smaller max stack or max locals', BEHAVIOUR), ('field constant value', BEHAVIOUR),
    ('constant or conversion', BEHAVIOUR), ('boxing', BEHAVIOUR), ('other method called', BEHAVIOUR), ('other field used', BEHAVIOUR),
    ('checkcast lost', BEHAVIOUR), ('checkcast added', BEHAVIOUR), ('checkcast to another type', BEHAVIOUR),
    ('other target of a method reference', BEHAVIOUR), ('signature polymorphic call', BEHAVIOUR), ('serializable lambda', BEHAVIOUR),
    ('exception table', BEHAVIOUR), ('other instructions', BEHAVIOUR), ('order of the instructions or slots', BEHAVIOUR), ('branches', BEHAVIOUR),
    ('superclass or interfaces', BEHAVIOUR), ('members of the class', BEHAVIOUR), ('flags', BEHAVIOUR),
    ('visible annotations', REFLECTION), ('generic signature', REFLECTION), ('parameters or exceptions', REFLECTION),
    ('nest, inner classes or record', REFLECTION), ('order of the members', REFLECTION), ('other attribute', REFLECTION),
    ('other return type of the same method', NEUTRAL), ('other owner of the same method', NEUTRAL), ('empty finally kept', NEUTRAL),
    ('capture of the lambdas', NEUTRAL), ('synthetic members', NEUTRAL), ('captured variables', NEUTRAL), ('local variable slots', NEUTRAL),
    ('duplicate bootstrap methods', NEUTRAL), ('stack map or larger stack', NEUTRAL), ('invisible annotations', NEUTRAL),
    ('Deprecated attribute', NEUTRAL), ('unused constants', NEUTRAL),
]
RANK = {name: index for index, (name, _) in enumerate(CAUSES)}
EFFECT = dict(CAUSES)
REFERENCE = re.compile(r"\((\d+), '([^']*)', '([^']*)', '([^']*)'\)")
INVOKES, FIELDS = {182, 183, 184, 185}, {178, 179, 180, 181}
SLOTS = {*range(21, 46), *range(54, 79), 132, 169, 87, 88, 89}
JUMPS = {*range(153, 169), 170, 171, 198, 199}


def operations(lines):
    result = []
    for line in lines:
        if match := re.match(r'(\d+)x (\d+) ?(.*)', line):
            result.append((int(match.group(1)), int(match.group(2)), match.group(3)))
    return result


def references(items, codes):
    found = []
    for _, code, operand in items:
        if code in codes and (match := REFERENCE.search(operand)):
            found.append((code, *match.groups()[1:]))
    return found


def synthetic(name):
    return name.startswith(('lambda$', 'access$')) or name == '<init>' or 'deserializeLambda' in name


def implementations(items):
    found = []
    for _, code, operand in items:
        if code == 186:
            found += [match for match in REFERENCE.findall(operand) if match[1] not in ('java/lang/invoke/LambdaMetafactory', 'java/lang/invoke/StringConcatFactory')]
    return found


def instructions(member, detail):
    left, right = operations(detail['only javac']), operations(detail['only merapi'])
    if 'deserializeLambda' in str(member):
        return {'serializable lambda'}
    causes = set()
    codes = {code for _, code, _ in left + right}
    if not codes:
        return {'order of the instructions or slots'}
    count = lambda items, code: sum(number for number, other, _ in items if other == code)
    calls, others = references(left, INVOKES), references(right, INVOKES)
    polymorphic = [call for call in calls + others if call[1] in ('java/lang/invoke/MethodHandle', 'java/lang/invoke/VarHandle')]
    if polymorphic:
        causes.add('signature polymorphic call')
        codes -= INVOKES | {189, 83, 192} | set(range(1, 18))
    else:
        for code, owner, name, descriptor in calls:
            if synthetic(name) or name in ('valueOf', 'intValue', 'longValue', 'doubleValue', 'floatValue', 'booleanValue') and owner.startswith('java/lang/'):
                continue
            if any(other[2:] == (name, descriptor) for other in others):
                causes.add('other owner of the same method')
            elif any(other[2] == name and other[3].split(')')[0] == descriptor.split(')')[0] for other in others):
                causes.add('other return type of the same method')
            else:
                causes.add('other method called')
        for code, owner, name, descriptor in others:
            if not synthetic(name) and not any(call[2] == name for call in calls):
                causes.add('boxing' if name == 'valueOf' and owner.startswith('java/lang/') else 'other method called')
        if any(name in ('valueOf', 'intValue', 'longValue', 'doubleValue', 'floatValue', 'booleanValue') and owner.startswith('java/lang/')
               for _, owner, name, _ in calls):
            causes.add('boxing')
        lost, added = count(left, 192), count(right, 192)
        if lost > added:
            causes.add('checkcast lost')
        elif added > lost:
            causes.add('checkcast added')
        elif lost and causes <= {'other owner of the same method'}:
            causes.add('checkcast to another type')
    used, unused = references(left, FIELDS), references(right, FIELDS)
    if used or unused:
        plain = [field for field in used + unused if not re.search(r'^(val|this)\$|assertionsDisabled|\$SwitchMap|\$VALUES', field[2])]
        causes.add('other field used' if plain else 'captured variables')
    if 186 in codes:
        one, two = ({(owner, name) for _, owner, name, _ in implementations(items) if 'lambda$' not in name} for items in (left, right))
        causes.add('other target of a method reference' if one != two else 'capture of the lambdas')
    if 191 in codes and count(right, 191) > count(left, 191):
        causes.add('empty finally kept')
        codes -= {191, 167} | SLOTS
    literals = {code for code in codes if 1 <= code <= 20}
    if (literals or codes & set(range(96, 152))) and not polymorphic and not causes & {'empty finally kept'}:
        causes.add('constant or conversion')
    known = INVOKES | FIELDS | SLOTS | JUMPS | {186, 191, 192, *range(1, 21), *range(96, 152)}
    if codes - known and not polymorphic:
        created = {code for code in codes - known}
        if not (created <= set(range(172, 178)) or created <= {187} and causes):
            causes.add('other instructions')
    if codes & JUMPS:
        causes.add('branches')
    if codes and codes <= SLOTS:
        causes.add('local variable slots')
    return causes or {'other instructions'}


def causes_of(entry, rejected=False):
    causes = {'not loaded by the JVM'} if rejected else set()
    kinds = {kind for kind, *_ in entry['differences']}
    for kind, member, detail in entry['differences']:
        if kind == 'method instructions':
            causes |= instructions(member, detail)
        elif kind in ('method max stack', 'method max locals'):
            smaller = all(str(value).isdigit() for value in detail) and int(detail[1]) < int(detail[0])
            causes.add('smaller max stack or max locals' if smaller and 'method instructions' not in kinds else 'stack map or larger stack')
        elif kind == 'method exception table':
            if 'method instructions' not in kinds:
                causes.add('exception table')
        elif kind in ('method stack map', 'class BootstrapMethods'):
            if 'method instructions' not in kinds:
                causes.add('stack map or larger stack' if 'stack' in kind else 'duplicate bootstrap methods')
        elif kind == 'class bootstrap duplicates':
            causes.add('duplicate bootstrap methods')
        elif kind == 'unused constants':
            causes.add('unused constants')
        elif kind.startswith('synthetic ') or kind == 'class InnerClasses' or kind.startswith('method only') and str(member).startswith('<'):
            causes.add('captured variables' if re.match(r'(val|this)\$', str(member)) else 'synthetic members')
        elif ' only ' in kind:
            causes.add('members of the class')
        elif 'Deprecated' in kind:
            causes.add('Deprecated attribute')
        elif 'RuntimeVisible' in kind or 'AnnotationDefault' in kind:
            causes.add('visible annotations')
        elif 'RuntimeInvisible' in kind or kind == 'method code attributes':
            causes.add('invisible annotations')
        elif 'Signature' in kind:
            causes.add('generic signature')
        elif kind in ('method MethodParameters', 'method Exceptions'):
            causes.add('parameters or exceptions')
        elif kind == 'field ConstantValue':
            causes.add('field constant value')
        elif 'flags' in kind:
            causes.add('flags')
        elif kind in ('superclass', 'interfaces'):
            causes.add('superclass or interfaces')
        elif kind.endswith(' order'):
            causes.add('order of the members')
        elif kind in ('class NestMembers', 'class NestHost', 'class Record', 'class PermittedSubclasses', 'class EnclosingMethod'):
            causes.add('nest, inner classes or record')
        elif kind == 'method Code' or kind == 'not readable':
            causes.add('other instructions')
        else:
            causes.add('other attribute')
    return sorted(causes, key=RANK.get)


def table(results):
    rows = {}
    for result in results:
        for path, entry in (result.get('residual') or {}).items():
            rows[result['name'], path] = causes_of(entry, path in (result.get('rejected') or {}))
    return rows


def load(path):
    return json.loads(pathlib.Path(path).read_text())


def tally(rows):
    return collections.Counter(causes[0] for causes in rows)


def summary(results):
    shared, identical = (sum(result.get(key) or 0 for result in results) for key in ('shared', 'identical'))
    return {'projects compared': sum(bool(result.get('shared')) for result in results), 'class files on both sides': shared,
            'identical (%)': f'{100 * identical / (shared or 1):.3f}', 'normalized': sum(result.get('normalized') or 0 for result in results),
            'different after the normalization': sum(len(result.get('residual') or {}) for result in results),
            'on one side only': sum(len(result.get('only_javac') or []) + len(result.get('only_merapi') or []) for result in results),
            'handed over to javac': sum(result.get('handed_over') or 0 for result in results),
            'rejected with Merapi only': sum(len(result.get('rejected') or {}) for result in results)}


def cell(text, length=150):
    return re.sub(r'[|`<>\r\n]+', ' ', str(text)).replace('::', ':')[:length]


def main():
    current = load(sys.argv[1])
    rows = table(current)
    print('### Causes of the differences\n')
    print('A class file counts once, for its first cause in this order.\n')
    print('| Cause | Effect | Class files | Projects | Example |\n|---|---|---|---|---|')
    counts = tally(rows.values())
    for name, effect in CAUSES:
        if counts[name]:
            keys = [key for key, causes in rows.items() if causes[0] == name]
            print(f'| {name} | {effect} | {counts[name]} | {len({project for project, _ in keys})} | {cell(" ".join(keys[0]))} |')
    result = {'causes': {f'{project} {path}': causes for (project, path), causes in rows.items()}}
    if len(sys.argv) > 2 and sys.argv[2] != '-':
        previous = load(sys.argv[2])
        before = table(previous)
        names = {project['name'] for project in current}
        previous = [project for project in previous if project['name'] in names]
        before = {key: causes for key, causes in before.items() if key[0] in names}
        compared = [{project['name'] for project in side if project.get('shared')} for side in (previous, current)]
        both = compared[0] & compared[1]
        random = [{(project['name'], path) for project in side for path in project.get('non_deterministic') or []} for side in (previous, current)]
        new = {key: causes for key, causes in rows.items() if key not in before and key[0] in both and key not in random[0]}
        fixed = {key: causes for key, causes in before.items() if key not in rows and key[0] in both and key not in random[1]}
        moved = {key: (before[key], rows[key]) for key in rows.keys() & before.keys() if before[key][0] != rows[key][0]}
        print(f'\n### Against {cell(sys.argv[3]) if len(sys.argv) > 3 else "the previous run"}\n')
        print('| | Before | Now |\n|---|---|---|')
        one, two = summary(previous), summary(current)
        for key in one:
            print(f'| {key} | {one[key]} | {two[key]} |')
        print(f'\n{len(new)} class files newly different, {len(fixed)} repaired, {len(moved)} with another first cause. '
              f'Projects compared in one run only: {", ".join(sorted(compared[0] ^ compared[1])) or "none"}. '
              f'Class files left out because javac alone varied in one of the runs: {len([key for key in rows.keys() ^ before.keys() if key in random[0] | random[1]])}.')
        gained, repaired = tally(new.values()), tally(fixed.values())
        print('\n| Cause | Newly different | Repaired | Before | Now |\n|---|---|---|---|---|')
        old = tally(before.values())
        for name, _ in CAUSES:
            if old[name] or counts[name]:
                print(f'| {name} | {gained[name]} | {repaired[name]} | {old[name]} | {counts[name]} |')
        if new:
            print('\n#### Newly different\n')
            for (project, path), causes in sorted(new.items(), key=lambda item: (RANK[item[1][0]], item[0]))[:200]:
                print(f'- {causes[0]}: {project} {cell(path, 200)}')
        lines = lambda rows: {f'{project} {path}': causes for (project, path), causes in rows.items()}
        result.update(new=lines(new), repaired=lines(fixed), moved={f'{project} {path}': pair for (project, path), pair in moved.items()})
    if len(sys.argv) > 4:
        pathlib.Path(sys.argv[4]).write_text(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
