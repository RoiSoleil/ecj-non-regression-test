import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import machine  # noqa: E402

spec = importlib.util.spec_from_file_location('metrics', SCRIPTS / 'metrics.py')
metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(metrics)

SEQUENTIAL = '''10:00:00.000 [INFO] Scanning for projects...
10:00:01.000 [INFO] -------------------------< org.example:one >--------------------------
10:00:01.000 [INFO] Building One 1.0                                                  [1/2]
10:00:02.000 [INFO] --- resources:3.3.1:resources (default-resources) @ one ---
10:00:03.000 [INFO] --- compiler:3.13.0:compile (default-compile) @ one ---
10:00:05.500 [INFO] --- maven-compiler-plugin:3.13.0:testCompile (default-testCompile) @ one ---
10:00:06.000 [INFO] <w> webpack
10:00:07.250 [INFO]
10:00:07.250 [INFO] -------------------------< org.example:two >--------------------------
10:00:07.250 [INFO] Building Two 1.0                                                  [2/2]
10:01:00.000 [INFO] Downloading from central: https://example.org/a.jar
10:02:00.000 [INFO] --- compiler:3.13.0:compile (default-compile) @ two ---
10:02:01.000 [INFO] Reactor Summary for One 1.0:
10:02:01.500 [INFO] BUILD SUCCESS
'''


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def times(self, text):
        log = self.dir / 'run.log'
        log.write_text(text)
        return metrics.compile_seconds(log), metrics.module_compile_times(log)['compile_module_s']

    def run_script(self, *command, **env):
        return subprocess.run([str(part) for part in command], cwd=self.dir, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', **env},
                              capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL).stdout


class CompileTime(Case):
    def test_module_header_closes_the_goal(self):
        self.assertEqual(self.times(SEQUENTIAL), (118.0, 5.25))

    def test_header_of_older_maven(self):
        lines = [line for line in SEQUENTIAL.splitlines(True) if '>---' not in line]
        self.assertEqual(self.times(''.join(lines)), (118.0, 5.25))

    def test_single_module(self):
        text = SEQUENTIAL.split('10:00:07.250')[0] + '10:00:07.000 [INFO] BUILD SUCCESS\n'
        self.assertEqual(self.times(text), (4.0, 4.0))

    def test_midnight(self):
        text = SEQUENTIAL.replace('10:00:0', '23:59:5').replace('10:01', '00:01').replace('10:02', '00:02')
        self.assertEqual(self.times(text.replace('23:59:57.250', '00:00:00.250')), (128.0, 8.25))

    def test_clock_that_steps_back(self):
        text = SEQUENTIAL.replace('10:00:05.500', '10:00:02.990')
        self.assertEqual(self.times(text)[1], 5.26)

    def test_no_time_stamp(self):
        self.assertEqual(self.times('\n'.join(line[13:] for line in SEQUENTIAL.splitlines())), (None, None))

    def test_no_compiler_goal(self):
        self.assertEqual(self.times('10:00:00.000 [INFO] BUILD SUCCESS\n'), (None, None))

    def test_interleaved_modules_are_not_measured(self):
        threads = '10:00:00.500 [INFO] Using the MultiThreadedBuilder implementation with a thread count of 4\n'
        self.assertEqual(self.times(threads + SEQUENTIAL), (118.0, None))
        single = threads + SEQUENTIAL.split('10:00:07.250')[0] + '10:00:07.000 [INFO] BUILD SUCCESS\n'
        self.assertEqual(self.times(single), (4.0, 4.0))

    def test_metrics_file(self):
        run = self.dir / 'runs' / '1'
        run.mkdir(parents=True)
        (run / 'time').write_text('130.0 200.5 10.5 1048576\n')
        (run / 'run.log').write_text(SEQUENTIAL)
        data = json.loads(self.run_script(sys.executable, SCRIPTS / 'metrics.py', 0, 0, run, SAME_RUNNER_POSITION='2', SAME_RUNNER_MODE='warm'))
        self.assertEqual((data['compile_s'], data['compile_module_s'], data['compile_threads']), (118.0, 5.25, 1))
        self.assertEqual(data['same_runner'], {'position': 2, 'warmed': True})
        self.assertNotIn('same_runner', json.loads(self.run_script(sys.executable, SCRIPTS / 'metrics.py', 0, 0, run, SAME_RUNNER_POSITION='')))


def record(job, model, label, start, end, projects=('One',), **extra):
    return {'job': job, 'labels': label.split('-'), 'projects': list(projects), 'cpu': {'model': model}, 'benchmark': 1,
            'start': {'single_s': start, 'valid': True}, 'end': {'single_s': end, 'valid': True}, **extra}


class Machine(Case):
    def write(self, *records):
        for item in records:
            path = self.dir / 'machines' / f"{item['job']}.json"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(item))
        return machine.load(self.dir / 'machines')

    def test_slow_and_drifting_machines(self):
        records = self.write(record('a', 'A', 'javac', 1, 1), record('b', 'A', 'merapi', 1, 1, ['Two']),
                             record('c', 'A', 'merapi', 3, 3, ['Three']), record('d', 'B', 'merapi', 1.4, 1.4, ['Four']),
                             record('e', 'B', 'merapi', 1.4, 1.7, ['Five']), record('f', 'B', 'javac', 1.4, 1.4, ['Six'], steal_pct=9.0))
        self.assertEqual(sorted(machine.assess(records)), ['c', 'e', 'f'])

    def test_incomplete_records(self):
        broken = record('a', 'A', 'javac', 1, 1)
        del broken['end']
        records = self.write(broken)
        (self.dir / 'machines' / 'x.json').write_text('{')
        self.assertEqual(list(records), [('One', 'javac')])
        self.assertEqual(machine.assess(machine.load(self.dir / 'machines')), {})
        self.assertEqual(machine.load(self.dir / 'missing'), {})

    def test_record(self):
        path = self.dir / 'machines' / 'result-g001-javac.json'
        env = {'JOB_ID': 'result-g001-javac', 'LABELS': 'javac', 'PROJECTS': '["One"]'}
        self.run_script(sys.executable, SCRIPTS / 'machine.py', 'start', path, **env)
        self.run_script(sys.executable, SCRIPTS / 'machine.py', 'end', path, **env)
        data = json.loads(path.read_text())
        self.assertTrue(data['start']['valid'] and data['end']['valid'])
        self.assertTrue(data['cpu']['model'])
        self.assertFalse({os.uname().nodename, os.environ.get('USER') or '\0'} & set(path.read_text().split('"')))


class Reports(Case):
    def results(self, module):
        directory = self.dir / 'artifacts' / 'results'
        directory.mkdir(parents=True, exist_ok=True)
        for name in ('One', 'Two', 'Three'):
            for label, seconds in (('javac', 40.0), ('merapi', 10.0)):
                (directory / f'{name}-{label}.status').write_text('success\n')
                data = {'wall_s': seconds * 3, 'cpu_s': seconds, 'compile_s': seconds, 'classes': 5, 'single_build': True}
                if module:
                    data['compile_module_s'] = None if name == 'Three' else 8.0 if label == 'javac' else 2.0
                (directory / f'{name}-{label}.metrics').write_text(json.dumps(data))
        return directory

    def dashboard(self, results, run, *options):
        self.run_script(sys.executable, SCRIPTS / 'dashboard-data.py', '--results', results, '--site', self.dir / 'site', '--run-id', run,
                        '--labels', 'javac,merapi', '--projects', ROOT / 'projects.json', *options)
        return json.loads((self.dir / 'site' / 'data' / 'runs' / run / 'summary.json').read_text())

    def test_older_results(self):
        results = self.results(False)
        output = self.run_script(sys.executable, SCRIPTS / 'perf-compare.py', results, 'javac', 'merapi', '--html', 'report.html')
        self.assertIn('| Compile time | 3 | 120.0 s | 30.0 s | 4.000× | 3 |', output)
        self.assertNotIn('| Compile time within the module |', output)
        summary = self.dashboard(results, '1')
        self.assertIsNone(summary['run']['median']['merapi_javac_compile_module_s'])
        self.assertNotIn('machines', summary)

    def test_new_results(self):
        results = self.results(True)
        machines = results.parent / 'machines'
        machines.mkdir()
        for item in (record('result-g0-javac', 'A', 'javac', 1, 1, ['One', 'Two']), record('result-g0-merapi', 'B', 'merapi', 1, 1),
                     record('result-g1-merapi', 'A', 'merapi', 1, 1.5, ['Two'])):
            (machines / f"{item['job']}.json").write_text(json.dumps(item))
        output = self.run_script(sys.executable, SCRIPTS / 'perf-compare.py', results, 'javac', 'merapi', '--html', 'report.html')
        self.assertIn('| Compile time | 3 | 120.0 s | 30.0 s | 4.000× | 3 |', output)
        self.assertIn('| Compile time within the module | 2 | 16.0 s | 4.0 s | 4.000× | 2 |', output)
        self.assertIn('| Compile time within the module, same CPU model | 1 |', output)
        self.assertIn('result-g1-merapi: +50 % during the job', output)
        self.assertIn('Compile time within the module', (self.dir / 'report.html').read_text())
        summary = self.dashboard(results, '2')
        self.assertEqual(summary['run']['median']['merapi_javac_compile_module_s'], 0.25)
        self.assertEqual(summary['run']['median']['merapi_javac_compile_s'], 0.25)
        one = next(project for project in summary['projects'] if project['name'] == 'One')
        self.assertEqual(one['labels']['merapi']['machine'], 'result-g0-merapi')
        self.assertEqual(summary['machines']['result-g1-merapi']['warnings'], ['+50 % during the job'])


    def test_profiled_builds_have_their_own_speed(self):
        results = self.results(True)
        for name in ('One', 'Two'):
            path = results / f'{name}-merapi.metrics'
            path.write_text(json.dumps(json.loads(path.read_text()) | {'profiler': 'samply'}))
        output = self.run_script(sys.executable, SCRIPTS / 'perf-compare.py', results, 'javac', 'merapi')
        self.assertIn('| Compile time | 1 | 40.0 s |', output)
        self.assertIn('| Compile time (Merapi profiled) | 2 | 80.0 s |', output)
        self.assertIn('| Compile time within the module (Merapi profiled) | 2 | 16.0 s |', output)

    def test_warm_builds_on_the_same_machine(self):
        results = self.results(True)
        for position, label in enumerate(('javac', 'merapi'), 1):
            path = results / f'One-{label}.metrics'
            path.write_text(json.dumps(json.loads(path.read_text()) | {'warmup': False, 'same_runner': {'position': position, 'warmed': True}}))
        output = self.run_script(sys.executable, SCRIPTS / 'perf-compare.py', results, 'javac', 'merapi')
        self.assertIn('| One | 🟧 Merapi | compile | yes |', output)
        self.assertIn('changes with the project, after a build that is not measured.', output)

    def test_links_of_a_job_with_both_labels(self):
        results = self.results(True)
        (self.dir / 'plan.json').write_text(json.dumps([[{'id': 'g000', 'projects': ['One']}, {'id': 'g001', 'projects': ['Two']}]]))
        (self.dir / 'jobs').write_text('\n'.join(json.dumps({'name': f'shard 0 / build ({name})', 'html_url': name}) for name in (
            'g000 javac-merapi: One', 'g001 javac: Two', 'g001 merapi: Two')))
        (self.dir / 'artifacts.jsonl').write_text('\n'.join(json.dumps({'name': name, 'id': index}) for index, name in enumerate((
            'result-g000-javac-merapi', 'result-g001-javac', 'result-g001-merapi'))))
        summary = self.dashboard(results, '3', '--plan', 'plan.json', '--jobs', 'jobs', '--artifacts', 'artifacts.jsonl')
        projects = {project['name']: project for project in summary['projects']}
        self.assertEqual(projects['One']['jobs'], dict.fromkeys(('javac', 'merapi'), 'g000 javac-merapi: One'))
        self.assertEqual({label: url[-1] for label, url in projects['One']['artifacts'].items()}, {'javac': '0', 'merapi': '0'})
        self.assertEqual({label: url[-1] for label, url in projects['Two']['artifacts'].items()}, {'javac': '1', 'merapi': '2'})


class SameRunner(Case):
    def plan(self, *arguments):
        return [job for shard in json.loads(self.run_script(
            sys.executable, SCRIPTS / 'plan.py', '--jdk', '27', '--projects', 'JquickCurl,Dnsjava,Gson',
            '--labels', 'javac,merapi', '--durations', '/dev/null', *arguments)) for job in shard]

    def test_plan(self):
        jobs = self.plan('--same-runner', 'warm')
        labels = {project: sorted(job['label'] for job in jobs if project in job['projects']) for project in ('JquickCurl', 'Dnsjava', 'Gson')}
        self.assertEqual(labels, {'JquickCurl': ['javac-merapi'], 'Dnsjava': ['javac-merapi'], 'Gson': ['javac', 'merapi']})
        self.assertEqual({job['label'] for job in self.plan()}, {'javac', 'merapi'})
        self.assertEqual(self.plan(), self.plan('--same-runner', ''))
        with self.assertRaises(subprocess.CalledProcessError):
            self.plan('--same-runner', 'warm', '--labels', 'javac')

    def builds(self, mode, number):
        scripts = self.dir / 'scripts'
        scripts.mkdir(exist_ok=True)
        (self.dir / 'results').mkdir(exist_ok=True)
        (self.dir / 'logs').mkdir(exist_ok=True)
        (scripts / 'run-project.sh').write_text(
            'cat >/dev/null\necho "$1 $2 $3 ${SAME_RUNNER_POSITION:-} ${SAMPLY_DIR:+samply}" >> calls\ntouch "results/$1-$2.status" "logs/$1-$2.log"\n')
        (self.dir / 'calls').write_text('')
        self.run_script('bash', SCRIPTS / 'same-runner.sh', mode, PROJECTS='["One", "Two", "Three", "Four"]', GITHUB_RUN_NUMBER=str(number))
        return [line.split() for line in (self.dir / 'calls').read_text().splitlines()]

    def test_order(self):
        first, second = self.builds('alternate', 1), self.builds('alternate', 2)
        self.assertEqual(len(first), 8)
        self.assertEqual([call[1] for call in first[::2]], [call[1] for call in second[1::2]])
        self.assertEqual({call[1] for call in first[::2]}, {'javac', 'merapi'})
        self.assertTrue(all((call[1] == 'merapi') == ('samply' in call) for call in first))

    def test_warm(self):
        calls = self.builds('warm', 1)
        self.assertEqual([call[1:3] for call in calls[::3]], [['warmup', 'javac']] * 4)
        self.assertEqual(sorted(path.name for path in (self.dir / 'results').glob('One-*')), ['One-javac.status', 'One-merapi.status'])


if __name__ == '__main__':
    unittest.main()
