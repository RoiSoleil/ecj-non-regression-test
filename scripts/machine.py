#!/usr/bin/env python3
"""Records the machine of a build job and a short CPU benchmark at its start and at its end.

usage: machine.py start FILE    (JOB_ID, LABELS and PROJECTS, a JSON array, come from the environment)
       machine.py end FILE
FILE is machines/<job>.json; perf-compare.py and dashboard-data.py read the directory with load() and assess().
"""
import json
import multiprocessing
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import time

BENCHMARK = 1
STEPS = 300_000
ROUNDS = 5
EXPECTED = 3122905583
SLOW = 1.25
SLOW_ANY_CPU = 1.75
DRIFT = 0.10
STEAL = 2.0
FLAGS = ('hypervisor', 'avx', 'avx2', 'avx512f', 'avx512bw', 'avx512vl', 'avx512_vbmi', 'avx512_vbmi2', 'amx_tile',
         'bmi1', 'bmi2', 'adx', 'aes', 'vaes', 'pclmulqdq', 'vpclmulqdq', 'sha_ni', 'erms', 'fsrm', 'rtm',
         'constant_tsc', 'nonstop_tsc')
CPU_FIELDS = {'Model name:': 'model', 'Vendor ID:': 'vendor', 'CPU family:': 'family', 'Model:': 'model_id',
              'Stepping:': 'stepping', 'CPU(s):': 'cpus', 'Thread(s) per core:': 'threads_per_core',
              'Core(s) per socket:': 'cores_per_socket', 'Socket(s):': 'sockets', 'CPU max MHz:': 'max_mhz',
              'BogoMIPS:': 'bogomips', 'L1d cache:': 'l1d', 'L2 cache:': 'l2', 'L3 cache:': 'l3',
              'Hypervisor vendor:': 'hypervisor'}


def work(_=None):
    begin = time.perf_counter()
    table = list(range(1 << 16))
    x, total = 1, 0
    for _ in range(STEPS):
        x = (x * 1103515245 + 12345) & 0x7fffffff
        i = x >> 15
        table[i] ^= x
        total = (total + table[(i * 7) & 0xffff]) & 0xffffffff
    return time.perf_counter() - begin, total


def benchmark():
    begin = time.perf_counter()
    single = [work() for _ in range(ROUNDS)]
    cpus = len(os.sched_getaffinity(0))
    with multiprocessing.get_context('fork').Pool(cpus) as pool:
        pool.map(abs, range(cpus), chunksize=1)
        parallel = pool.map(work, range(cpus * 2), chunksize=1)
    seconds = [value for value, _ in single]
    return {'single_s': round(min(seconds), 4), 'single_median_s': round(statistics.median(seconds), 4),
            'parallel_s': round(statistics.median(value for value, _ in parallel), 4),
            'valid': {total for _, total in single + parallel} == {EXPECTED},
            'load': round(os.getloadavg()[0], 2), 'mhz': current_mhz(),
            'elapsed_s': round(time.perf_counter() - begin, 2)}


def read_lines(path):
    try:
        return pathlib.Path(path).read_text().splitlines()
    except OSError:
        return []


def current_mhz():
    values = [float(line.split(':')[1]) for line in read_lines('/proc/cpuinfo') if line.startswith('cpu MHz')]
    return [round(min(values)), round(max(values))] if values else None


def flat(entries):
    for entry in entries:
        yield entry.get('field'), entry.get('data')
        yield from flat(entry.get('children', []))


def cpu():
    try:
        output = subprocess.run(['lscpu', '-J'], capture_output=True, text=True, check=True, timeout=20,
                                env={**os.environ, 'LC_ALL': 'C'}).stdout
        fields = {}
        for field, data in flat(json.loads(output)['lscpu']):
            fields.setdefault(field, data)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        fields = {}
    present = set((fields.get('Flags:') or '').split())
    return {name: fields[field] for field, name in CPU_FIELDS.items() if fields.get(field)} \
        | {'flags': [flag for flag in FLAGS if flag in present]}


def memory_mb():
    for line in read_lines('/proc/meminfo'):
        if line.startswith('MemTotal:'):
            return round(int(line.split()[1]) / 1024)
    return None


def cpu_ticks():
    for line in read_lines('/proc/stat'):
        if line.startswith('cpu '):
            ticks = [int(value) for value in line.split()[1:9]]
            return {'total': sum(ticks), 'steal': ticks[7] if len(ticks) > 7 else 0}
    return None


def start(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        'job': os.environ.get('JOB_ID') or path.stem, 'labels': (os.environ.get('LABELS') or '').split('-'),
        'projects': json.loads(os.environ.get('PROJECTS') or '[]'), 'cpu': cpu(), 'memory_mb': memory_mb(),
        'image': {'os': os.environ.get('ImageOS', ''), 'version': os.environ.get('ImageVersion', '')},
        'kernel': platform.release(), 'libc': ' '.join(platform.libc_ver()), 'python': platform.python_version(),
        'benchmark': BENCHMARK, 'ticks': cpu_ticks(), 'start': benchmark()}))


def end(path):
    record = json.loads(path.read_text())
    before, after = record.pop('ticks', None), cpu_ticks()
    if before and after and after['total'] > before['total']:
        record['steal_pct'] = round(100 * (after['steal'] - before['steal']) / (after['total'] - before['total']), 2)
    record['end'] = benchmark()
    path.write_text(json.dumps(record))


def model(record):
    return (record.get('cpu') or {}).get('model') or 'unknown CPU'


def speed(record):
    values = [record[moment]['single_s'] for moment in ('start', 'end') if (record.get(moment) or {}).get('valid')]
    return statistics.mean(values) if values else None


def load(directory):
    records = {}
    for path in sorted(pathlib.Path(directory).glob('*.json')):
        try:
            record = json.loads(path.read_text())
            keys = [(project, label) for project in record['projects'] for label in record['labels']]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        records.update(dict.fromkeys(keys, record))
    return records


def distinct(records):
    return list({id(record): record for record in records.values()}.values())


def assess(records):
    machines = [record for record in distinct(records) if speed(record)]
    if not machines:
        return {}
    version = max(record.get('benchmark', 0) for record in machines)
    machines = [record for record in machines if record.get('benchmark', 0) == version]
    overall = statistics.median(speed(record) for record in machines)
    by_model = {}
    for record in machines:
        by_model.setdefault(model(record), []).append(speed(record))
    warnings = {}
    for record in machines:
        found = []
        same = speed(record) / statistics.median(by_model[model(record)])
        any_cpu = speed(record) / overall
        if same > SLOW:
            found.append(f'{same:.2f}x slower than the same CPU')
        elif any_cpu > SLOW_ANY_CPU:
            found.append(f'{any_cpu:.2f}x slower than the run')
        if all((record.get(moment) or {}).get('valid') for moment in ('start', 'end')):
            drift = record['end']['single_s'] / record['start']['single_s'] - 1
            if abs(drift) > DRIFT:
                found.append(f'{drift * 100:+.0f} % during the job')
        if record.get('steal_pct', 0) > STEAL:
            found.append(f"{record['steal_pct']:.1f} % of the CPU stolen by the host")
        if found:
            warnings[record['job']] = found
    return warnings


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ('start', 'end'):
        sys.exit('usage: machine.py start|end FILE')
    path = pathlib.Path(sys.argv[2])
    (start if sys.argv[1] == 'start' else end)(path)
    print(path.read_text())


if __name__ == '__main__':
    main()
