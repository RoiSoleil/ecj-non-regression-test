#!/usr/bin/env python3
import argparse
import collections
import gzip
import json
import pathlib

parser = argparse.ArgumentParser(
    description='Markdown table of the hottest functions of the samply profiles of each project directory.',
    usage='samply-top.py <dir of project dirs of *.json.gz profiles> [--top N] [--lib SUBSTRING]')
parser.add_argument('dir')
parser.add_argument('--top', type=int, default=15)
parser.add_argument('--lib', help='only the samples with a frame in a library whose name contains SUBSTRING')
parser.add_argument('--all', type=int, default=0, metavar='N', help='first the N hottest functions of all the projects together')
options = parser.parse_args()


def normalized_id(debug_id):
    return debug_id.replace('-', '').upper()[:32]


def load_symbols(profile_path):
    sidecar = profile_path.with_suffix('.syms.json')
    if not sidecar.is_file():
        return {}
    data = json.loads(sidecar.read_text())
    strings = data.get('string_table', [])
    libraries = {}
    for library in data.get('data', []):
        table = library.get('symbol_table', [])
        addresses = {rva: strings[table[index]['symbol']] for rva, index in library.get('known_addresses', [])}
        libraries.setdefault((library.get('debug_name'), normalized_id(library.get('debug_id', ''))), {}).update(addresses)
        libraries.setdefault((library.get('debug_name'), None), addresses)
    return libraries


def column(table, key, length):
    values = table.get(key)
    return values if isinstance(values, list) and len(values) >= length else [None] * length


def read_profile(path, lib_filter=None):
    self_time, total_time = collections.Counter(), collections.Counter()
    profile = json.loads(gzip.open(path).read())
    libs = profile.get('libs', [])
    symbols = load_symbols(path)
    shared_strings = profile.get('shared', {}).get('stringArray')
    cpu = all_cpu = 0.0
    for thread in profile.get('threads', []):
        strings = thread.get('stringArray', shared_strings) or []
        frames, funcs, resources = thread['frameTable'], thread['funcTable'], thread['resourceTable']
        stacks, samples = thread['stackTable'], thread['samples']
        frame_func = frames['func']
        frame_address = column(frames, 'address', len(frame_func))
        func_name, func_resource = funcs['name'], column(funcs, 'resource', len(funcs['name']))
        resource_lib = column(resources, 'lib', resources.get('length', 0))
        names = {}
        frame_libs = {}

        def frame_lib(frame):
            if frame not in frame_libs:
                resource = func_resource[frame_func[frame]]
                lib = resource_lib[resource] if resource is not None and resource >= 0 else None
                frame_libs[frame] = (libs[lib].get('debugName') or libs[lib].get('name') or '') \
                    if lib is not None and 0 <= lib < len(libs) else ''
            return frame_libs[frame]

        def frame_name(frame):
            if frame in names:
                return names[frame]
            func = frame_func[frame]
            name = strings[func_name[func]] if func_name[func] is not None else '?'
            resource = func_resource[func]
            lib = resource_lib[resource] if resource is not None and resource >= 0 else None
            if lib is not None and 0 <= lib < len(libs):
                debug_name = libs[lib].get('debugName') or libs[lib].get('name')
                table = symbols.get((debug_name, normalized_id(libs[lib].get('breakpadId', '')))) \
                    or symbols.get((debug_name, None)) or {}
                address = frame_address[frame]
                if address is not None and address >= 0 and address in table:
                    name = table[address]
                elif name.startswith('0x'):
                    name = f'{debug_name} (no symbol)'
            names[frame] = name
            return name

        matching = {}

        def in_lib(stack):
            pending = []
            while stack is not None and stack not in matching:
                if lib_filter in frame_lib(stacks['frame'][stack]):
                    matching[stack] = True
                    break
                pending.append(stack)
                stack = stacks['prefix'][stack]
            found = stack is not None and matching[stack]
            for item in pending:
                matching[item] = found
            return found

        count = samples['length']
        stack_column = samples['stack']
        deltas = samples.get('threadCPUDelta')
        if not isinstance(deltas, list) or len(deltas) < count:
            continue
        for index in range(count):
            stack = stack_column[index]
            weight = deltas[index]
            if stack is None or not weight:
                continue
            all_cpu += weight
            if lib_filter and not in_lib(stack):
                continue
            cpu += weight
            self_time[frame_name(stacks['frame'][stack])] += weight
            seen = set()
            while stack is not None:
                name = frame_name(stacks['frame'][stack])
                if name not in seen:
                    seen.add(name)
                    total_time[name] += weight
                stack = stacks['prefix'][stack]
    return cpu, all_cpu, self_time, total_time


def cell(text):
    text = text if len(text) <= 120 else text[:117] + '...'
    return text.replace('|', '\\|').replace('`', "'")


root = pathlib.Path(options.dir)
projects = sorted(path for path in root.iterdir() if path.is_dir()) if root.is_dir() else []
print('### Merapi profiles (samply)')
print()
if not any(next(project.glob('*.json.gz'), None) for project in projects):
    print('No profile.')
output, all_self, all_total, all_cpu_sum = [], collections.Counter(), collections.Counter(), 0.0


def table(self_time, total_time, cpu, top):
    lines = ['| Function | Self CPU | Self % | Total % |', '|---|---:|---:|---:|']
    for name, value in self_time.most_common(top):
        lines.append(f'| `{cell(name)}` | {value / 1e3:.0f} ms | {100 * value / cpu:.1f} % | {100 * total_time[name] / cpu:.1f} % |')
    return '\n'.join(lines + [''])


for project in projects:
    profiles = sorted(project.glob('*.json.gz'))
    if not profiles:
        continue
    self_time, total_time = collections.Counter(), collections.Counter()
    cpu, all_cpu, unreadable = 0.0, 0.0, []
    for path in profiles:
        try:
            profile_cpu, profile_all_cpu, profile_self, profile_total = read_profile(path, options.lib)
        except Exception as error:
            unreadable.append(f'{path.name}: unreadable profile ({type(error).__name__}: {error})')
            continue
        cpu += profile_cpu
        all_cpu += profile_all_cpu
        self_time.update(profile_self)
        total_time.update(profile_total)
    output.append(f'#### {project.name}: {len(profiles)} profiles, {cpu / 1e6:.2f} s of CPU'
          + (f' in the samples with a frame of {options.lib} (of {all_cpu / 1e6:.2f} s)' if options.lib else '')
          + (f', {len(unreadable)} unreadable' if unreadable else ''))
    output.append('')
    for line in unreadable:
        output.append(f'- {cell(line)}')
    if unreadable:
        output.append('')
    if not cpu:
        continue
    output.append(table(self_time, total_time, cpu, options.top))
    all_self.update(self_time)
    all_total.update(total_time)
    all_cpu_sum += cpu
if options.all and all_cpu_sum:
    print(f'#### All the projects together: {all_cpu_sum / 1e6:.2f} s of CPU')
    print()
    print(table(all_self, all_total, all_cpu_sum, options.all))
print('\n'.join(output))
