#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_'), HERE / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


logs, digests = load('tests-collect'), load('class-digests')
root, run, store, output = (pathlib.Path(argument) for argument in sys.argv[1:5])
side, number, code, seconds, attempts = sys.argv[5], *map(int, sys.argv[6:10])
root = root.resolve()
outputs, arguments = set(), {}
with open(run / 'build.log', encoding='utf-8', errors='replace') as lines:
    for line in lines:
        if match := re.match(r'^\[INFO\] Compiling \d+ source files? .* to (\S+)\s*$', line):
            outputs.add(match.group(1))
        elif match := re.match(r'^(?:\[DEBUG\] )?-d (\S+) (.*)$', line):
            options = f'-d {match.group(1)} {match.group(2)}'
            path = pathlib.Path(match.group(1))
            if path.is_relative_to(root):
                entries = []
                for option in ('-classpath', '--module-path'):
                    if found := re.search(rf'(?:^| ){option} (\S+)', options):
                        entries += [entry for entry in found.group(1).split(':') if entry]
                arguments.setdefault(path.relative_to(root).as_posix(), []).append(entries)
declared = re.compile('(^|/)(' + '|'.join(sorted(map(re.escape, outputs)) or ['target/classes']) + ')/')
classes = {}
for directory, _, files in os.walk(root):
    for name in files:
        path = pathlib.Path(directory, name)
        relative = path.relative_to(root).as_posix()
        if not name.endswith('.class') or path.is_symlink() or '\n' in relative or not (
                digests.OUTPUT.search(os.fsencode(relative)) or declared.search(relative)):
            continue
        data = path.read_bytes()
        source = digests.source_file(data)
        if source is not None and not source.endswith('.java'):
            continue
        classes[relative] = hashlib.sha256(data).hexdigest()
        target = store / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
facts = {**logs.read_log(run / 'build.log'), **logs.loaded(run)}
invocations = run / 'invocations'
handed = 0
with open(run / 'build.log', encoding='utf-8', errors='replace') as lines:
    handed = sum('javac compiles the sources instead' in line for line in lines)
facts.pop('modules')
facts.pop('goals')
output.write_text(json.dumps({
    'side': side, 'run': number, 'code': code, 'seconds': seconds, 'attempts': attempts, 'timeout': code in (124, 137), **facts,
    'handed_over': handed, 'maven': (root / 'pom.xml').is_file(),
    'invocations': sum(1 for line in invocations.read_text().splitlines() if line not in ('-version', '-fullversion', '--version')) if invocations.exists() else 0,
    'root': str(root), 'arguments': arguments, 'classes': classes}))
