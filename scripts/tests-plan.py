#!/usr/bin/env python3
import hashlib
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import plan  # noqa: E402

ROOT = plan.ROOT
sample = json.loads((ROOT / 'tests-sample.json').read_text())
projects = {project['name']: project for project in json.loads((ROOT / 'projects.json').read_text())}
maven = [name for name, project in projects.items() if re.search(r'(^|[ /])mvnw?( |$)', project['cmd'])]

unknown = [name for name in sample['fixed'] if name not in maven]
if unknown or len(set(sample['fixed'])) != len(sample['fixed']):
    sys.exit(f'fixed: unknown, not built by Maven or duplicated: {unknown}')
order = sorted((name for name in maven if name not in sample['fixed']),
               key=lambda name: hashlib.sha256(f"{sample['seed']}:{name}".encode()).hexdigest())
drawn = order[:sample['drawn']]
jobs = [{'name': name, 'origin': origin, 'jdk': plan.exact_jdk(projects[name].get('jdk') or plan.DEFAULT_JDK, plan.DEFAULT_PLATFORM)}
        for origin, names in (('fixed', sample['fixed']), ('drawn', drawn)) for name in names]
if len(jobs) > plan.SHARD:
    sys.exit(f'{len(jobs)} projects: a matrix has at most {plan.SHARD} jobs')
print(json.dumps({'merapi': sample['merapi'], 'population': len(projects), 'maven': len(maven), 'jobs': jobs}))
