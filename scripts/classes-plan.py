#!/usr/bin/env python3
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import plan  # noqa: E402

GROUP_SECONDS = 900
GROUP_MAX = 8
OVERHEAD_SECONDS = 60
RUNNERS = 14
ROOT = plan.ROOT
settings = json.loads((ROOT / 'classes-run.json').read_text())
weights = json.loads((ROOT / 'classes-weights.json').read_text())
projects = json.loads((ROOT / 'projects.json').read_text())
settings['merapi'] = os.environ.get('MERAPI_REF') or settings['merapi']
settings['projects'] = [name.strip() for name in os.environ.get('PROJECTS', '').split(',') if name.strip()] or settings['projects']
selection = settings['projects'] or [project['name'] for project in projects]
unknown = sorted(set(selection) - {project['name'] for project in projects})
if unknown:
    sys.exit(f'unknown projects: {unknown}')


def weight(name):
    return weights.get(name) or {'classes': 0, 'javac': 120, 'merapi': 120}


def seconds(name):
    entry = weight(name)
    return 2 * entry['javac'] + entry['merapi'] + OVERHEAD_SECONDS


groups, opened = [], {}
for project in sorted((p for p in projects if p['name'] in set(selection)), key=lambda p: -weight(p['name'])['classes']):
    name, jdk = project['name'], project.get('jdk') or plan.DEFAULT_JDK
    alone = bool(project.get('pre')) or ' install' in project['cmd'] or seconds(name) > GROUP_SECONDS
    group = None if alone else opened.get(jdk)
    if group is None or len(group['projects']) >= GROUP_MAX or group['seconds'] + seconds(name) > GROUP_SECONDS:
        group = {'projects': [], 'jdk': plan.exact_jdk(jdk, plan.DEFAULT_PLATFORM), 'seconds': 0, 'classes': 0}
        groups.append(group)
        if not alone:
            opened[jdk] = group
    group['projects'].append(name)
    group['seconds'] += seconds(name)
    group['classes'] += weight(name)['classes']
groups.sort(key=lambda group: -group['classes'])
if len(groups) > plan.SHARD:
    sys.exit(f'{len(groups)} jobs: a matrix has at most {plan.SHARD}')
clock, finished = [0.0] * RUNNERS, []
for group in groups:
    slot = clock.index(min(clock))
    clock[slot] += group['seconds']
    finished.append((clock[slot], group['classes']))
total, covered, milestones = sum(count for _, count in finished) or 1, 0, {}
for end, count in sorted(finished):
    covered += count
    for part in (50, 80, 95):
        if covered >= total * part / 100:
            milestones.setdefault(part, end / 3600)
jobs = [{'id': f'c{index:03d}', 'projects': group['projects'], 'jdk': group['jdk']} for index, group in enumerate(groups)]
print(f'{len(selection)} projects, {len(jobs)} jobs, {total} class files known, {sum(g["seconds"] for g in groups) / 3600:.1f} runner hours, '
      f'about {max(clock) / 3600:.1f} h on {RUNNERS} runners; ' + ', '.join(f'{part} % of the class files after about {hours:.1f} h' for part, hours in milestones.items()),
      file=sys.stderr)
print(json.dumps({'merapi': settings['merapi'], 'jobs': jobs}))
