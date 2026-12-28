#!/usr/bin/env python3
import argparse
import collections
import gzip
import json
import pathlib
import re
import xml.etree.ElementTree as ET

LINE = r'^(?:[0-9:.]+ )?\[INFO\] '
COMPILING = re.compile(LINE + r'Compiling (\d+) source files? .*?with (\S+) \[')
GOAL = re.compile(LINE + r'-+(?: <+ )?\s*(\S+?):([^:\s]+):([\w-]+) (?:\(.*?\) )?@ (\S+)')
MODULE = re.compile(LINE + r'(.+?) \.{2,} ?(SUCCESS|FAILURE|SKIPPED)\b')
ERROR = re.compile(r'^(?:[0-9:.]+ )?\[ERROR\] (.*)')
COMPILE_ERROR = re.compile(r'\S+\.java:\[\d+(?:,\d+)?\]')
CODEGEN = re.compile(r'\bcom\.sun\.tools\.javac\.jvm\.Items ')
MERAPI = re.compile(r'\borg\.merapi\.api\.MerapiCompiler ')
OTHER_COMPILERS = re.compile(r'(?:(?:aspectj|scala|takari-lifecycle|tycho-compiler|groovy-eclipse|hierarchical)[\w-]*:(?:\w*[cC]ompile\w*|lifecycle))$')


def normalized(name):
    name = re.sub(r'\$\$Lambda[\w$/.]*', '$$Lambda#', name)
    name = re.sub(r'\b0x[0-9a-fA-F]+', '0x#', name)
    return re.sub(r'@[0-9a-f]{5,16}\b', '@#', name)


def read_reports(root, start):
    tests, messages = collections.defaultdict(list), {}
    for report in sorted(root.rglob('TEST-*.xml')):
        relative = report.relative_to(root)
        if 'target' not in relative.parts or {'failsafe-reports', 'test-classes', 'classes'} & set(relative.parts):
            continue
        if not report.is_file() or report.stat().st_mtime < start:
            continue
        module = '/'.join(relative.parts[:relative.parts.index('target')]) or '.'
        try:
            suite = ET.parse(report).getroot()
        except ET.ParseError as error:
            key = f'{module}|{report.stem[5:]}|<report not readable>'
            tests[key].append('error')
            messages[key] = str(error)
            continue
        for case in suite.iter('testcase'):
            key = '|'.join((module, normalized(case.get('classname') or ''), normalized(case.get('name') or '')))
            status = 'passed'
            for tag, value in (('failure', 'failed'), ('error', 'error'), ('skipped', 'skipped'),
                               ('flakyFailure', 'flaky'), ('flakyError', 'flaky')):
                element = case.find(tag)
                if element is not None:
                    status = value
                    if value != 'skipped':
                        text = f'{element.get("type") or ""}: {element.get("message") or ""}\n{element.text or element.findtext("stackTrace") or ""}'
                        messages.setdefault(key, text[:3000])
                    break
            tests[key].append(status)
    return {key: sorted(values) for key, values in tests.items()}, messages


def read_log(path):
    compiled, sources = collections.Counter(), collections.Counter()
    goals, modules, errors, compile_errors, build = collections.Counter(), {}, [], [], None
    with open(path, encoding='utf-8', errors='replace') as log:
        for line in log:
            if match := COMPILING.match(line):
                compiled[match.group(2)] += 1
                sources[match.group(2)] += int(match.group(1))
            elif match := GOAL.match(line):
                goals[f'{match.group(1)}:{match.group(3)}'] += 1
            elif match := MODULE.match(line):
                modules[match.group(1)] = match.group(2)
            elif match := ERROR.match(line):
                if COMPILE_ERROR.search(line):
                    compile_errors.append(match.group(1)[:500])
                elif match.group(1).startswith(('Failed to execute goal', 'COMPILATION ERROR')):
                    errors.append(match.group(1)[:1000])
            elif match := re.match(LINE + r'BUILD (SUCCESS|FAILURE)', line):
                build = match.group(1)
    return {'compilations': dict(compiled), 'sources': dict(sources), 'goals': dict(goals), 'modules': modules,
            'errors': errors[:50], 'compile_errors': compile_errors[:100], 'build': build,
            'other_compilers': sorted(goal for goal in goals if OTHER_COMPILERS.match(goal))}


def loaded(directory):
    found = {'javac_codegen': False, 'merapi_loaded': False, 'jvms': 0}
    for path in directory.glob('classload-*.log*'):
        found['jvms'] += 1
        with open(path, encoding='utf-8', errors='replace') as lines:
            for line in lines:
                found['javac_codegen'] |= bool(CODEGEN.search(line))
                found['merapi_loaded'] |= bool(MERAPI.search(line))
    return found


def main():
    parser = argparse.ArgumentParser()
    for name in ('root', 'run', 'classes', 'output'):
        parser.add_argument(name, type=pathlib.Path)
    parser.add_argument('--side', required=True)
    parser.add_argument('--number', type=int, required=True)
    parser.add_argument('--code', type=int, required=True)
    parser.add_argument('--seconds', type=int, required=True)
    parser.add_argument('--attempts', type=int, required=True)
    options = parser.parse_args()
    tests, messages = read_reports(options.root, (options.run / 'start').stat().st_mtime)
    digests = dict(line.rsplit(' ', 1) for line in
                   options.classes.read_bytes().decode('utf-8', 'replace').splitlines() if ' ' in line)
    result = {'side': options.side, 'run': options.number, 'code': options.code, 'seconds': options.seconds,
              'attempts': options.attempts, 'timeout': options.code in (124, 137),
              **read_log(options.run / 'build.log'), **loaded(options.run),
              'tests': tests, 'messages': messages, 'classes': digests}
    with gzip.open(options.output, 'wt', encoding='utf-8') as output:
        json.dump(result, output)


if __name__ == '__main__':
    main()
