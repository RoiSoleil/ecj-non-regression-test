#!/usr/bin/env python3
"""Compares javac and ECJ on every project: a Markdown summary on stdout and an optional HTML report.

usage: perf-compare.py <results dir> [javac label] [ecj label] [--html report.html]
Only projects that build successfully with both javac and the ECJ are compared: a failed build stops early and its
numbers would say nothing. The score of a project is the wall time of the whole build; the other metrics are shown
because they matter too (CPU time, peak memory, GC pauses). Runs on shared CI runners are noisy: differences under
5 % are reported as a tie.
"""
import argparse
import html
import json
import math
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import machine  # noqa: E402

parser = argparse.ArgumentParser(description='Compares javac and ECJ builds.')
parser.add_argument('results')
parser.add_argument('javac', nargs='?', default='javac')
parser.add_argument('ecj', nargs='?', default='head')
parser.add_argument('--html', metavar='FILE')
options = parser.parse_args()
results, javac, ecj, html_path = pathlib.Path(options.results), options.javac, options.ecj, options.html
NAME = 'Merapi' if ecj == 'merapi' else 'ECJ'
TIE = 0.05

# (key, title, unit, decimals): lower is better for all of them
METRICS = [('wall_s', 'Wall time', 's', 1), ('compile_s', 'Compile time', 's', 1),
           ('compile_module_s', 'Compile time within the module', 's', 1), ('cpu_s', 'CPU time', 's', 1),
           ('rss_mb', 'Peak memory', 'MB', 0), ('gc_pause_total_ms', 'GC pauses', 'ms', 0),
           ('gc_cpu_s', 'GC CPU', 's', 1), ('alloc_mb', 'Allocated', 'MB', 0)]
if NAME == 'Merapi':
    METRICS = [metric for metric in METRICS if metric[0] in ('wall_s', 'compile_s', 'compile_module_s', 'cpu_s')]


def load(name, label):
    status, metrics = results / f'{name}-{label}.status', results / f'{name}-{label}.metrics'
    if not (status.exists() and metrics.exists() and status.read_text().strip() == 'success'):
        return None
    try:
        data = json.loads(metrics.read_text())
    except ValueError:
        return None
    if data.get('classes') == 0:
        suspects.add(name)
        return None
    # a build that took no time is a broken measurement; the other metrics are optional (older results do not have them)
    return data if data.get('wall_s', 0) > 0 else None


def ratio(j, e, key):
    """ECJ / javac: below 1 ECJ is better, above 1 javac is better (clamped: a zero GC time must not break the means)."""
    if j[key] == 0:
        return 1.0 if e[key] == 0 else 1e3
    return max(e[key] / j[key], 1e-3)


def verdict(j, e, key):
    """'javac', 'ECJ' or 'tie' (a difference under 5 % of the larger value): lower is better."""
    if abs(j[key] - e[key]) <= TIE * max(j[key], e[key]):
        return 'tie'
    return 'ECJ' if e[key] < j[key] else 'javac'


def pct(r):
    """The ECJ figure compared with javac, as a signed percentage ('-48 %' = ECJ uses 48 % less)."""
    return 'n/a' if r >= 1e3 else f'{(r - 1) * 100:+.0f} %'


rows, skipped, suspects = [], [], set()
for name in sorted({p.name.rsplit('-', 1)[0] for p in results.glob(f'*-{javac}.metrics')}):
    j, e = load(name, javac), load(name, ecj)
    if j is None or e is None:
        if name not in suspects:
            skipped.append(name)
        continue
    # only the metrics that both builds have
    r = {k: ratio(j, e, k) for k, *_ in METRICS if j.get(k) is not None and e.get(k) is not None}
    # the speed of the compiler itself when it was measured (the compiler plugin alone), else the whole build
    score = 'compile_s' if 'compile_s' in r and j['compile_s'] > 0 and e['compile_s'] > 0 else 'wall_s'
    rows.append({'project': name, 'name': f"{name} (profiled: {e['profiler']})" if e.get('profiler') else name, 'j': j, 'e': e, 'r': r,
                 'score': score})
profiled = [row for row in rows if row['e'].get('profiler')]
overall = [row for row in rows if not row['e'].get('profiler')] or rows
PROFILED_NOTE = (f'{len(profiled)} of the {len(rows)} {NAME} builds ran under a profiler (marked profiled): their times '
                 f'include its overhead, they are slower than {NAME} alone. '
                 + ('The counts and overall figures leave them out.' if len(overall) < len(rows) else
                    'The counts and overall figures are those of profiled builds.')) if profiled else ''
rows.sort(key=lambda row: row['r'][row['score']])

wins = {'javac': 0, 'ECJ': 0, 'tie': 0}
for row in rows:
    row['winner'] = verdict(row['j'], row['e'], row['score'])
    if row in overall:
        wins[row['winner']] += 1
geo = {}
for k, *_ in METRICS:
    values = [row['r'][k] for row in overall if k in row['r']]
    if values:
        geo[k] = math.exp(sum(math.log(max(v, 1e-6)) for v in values) / len(values))
shown = [m for m in METRICS if m[0] in geo]

machines = machine.load(results.parent / 'machines')
warnings = machine.assess(machines)


def speedups(key, among):
    pairs = [(row['j'][key], row['e'][key]) for row in among if (row['j'].get(key) or 0) > 0 and (row['e'].get(key) or 0) > 0]
    values = [j / e for j, e in pairs]
    return {'projects': len(pairs), 'javac': sum(j for j, _ in pairs), 'other': sum(e for _, e in pairs),
            'median': statistics.median(values), 'three': sum(value >= 3 for value in values)} if pairs else None


def machines_of(row):
    return machines.get((row['project'], javac)), machines.get((row['project'], ecj))


COMPILE_NOTE = ('Compile time ends at the next goal: after the last goal of a module it also holds the dependency resolution '
                'of the next module. Compile time within the module ends at the header of the next module; it is not '
                'measured in the reactors built by several threads, whose output is interleaved.')
both = [(row, *machines_of(row)) for row in rows]
both = [(row, j, e) for row, j, e in both if j and e]
same_cpu = [row for row, j, e in both if machine.model(j) == machine.model(e) != 'unknown CPU']
same_machine = [row for row, j, e in both if j is e]
speed_rows = [(title + suffix, speedups(key, [row for row in among if bool(row['e'].get('profiler')) == is_profiled]))
              for suffix, is_profiled in (('', False), (f' ({NAME} profiled)', True))
              for title, key, among in
              (('Compile time', 'compile_s', rows),
               ('Compile time within the module', 'compile_module_s', rows),
               ('Compile time within the module, same CPU model', 'compile_module_s', same_cpu),
               ('Compile time within the module, same machine', 'compile_module_s', same_machine))]
speed_rows = [(title, figures) for title, figures in speed_rows if figures]
cpu_rows = []
for name in sorted({machine.model(record) for record in machines.values()}):
    records = [record for record in machine.distinct(machines) if machine.model(record) == name]
    speeds = [value for value in map(machine.speed, records) if value]
    cpu_rows.append((name, sum(javac in record['labels'] for record in records),
                     sum(ecj in record['labels'] for record in records), statistics.median(speeds) if speeds else None))
machine_notes = [f'{job}: ' + ', '.join(found) for job, found in sorted(warnings.items())]
pair_modes = {'warm' if row[side]['same_runner'].get('warmed') else 'alternate'
              for row in rows for side in 'je' if row[side].get('same_runner')}
PAIR_NOTE = ('The two compilers of some projects ran one after the other on the same machine, in an order that changes with the project'
             + (', after a build that is not measured.' if pair_modes == {'warm'} else
                ': the second build finds the dependencies in the local repository, do not compare their wall times.')) if pair_modes else ''


# ---- Markdown (GitHub step summary) ----
def warm(row):
    """'yes' when both measured builds came after a warm-up build, 'no' when none did, else which one did."""
    if 'warmup' not in row['j'] or 'warmup' not in row['e']:
        return 'unknown'   # results written before the field existed
    j, e = (row[side]['warmup'] or (row[side].get('same_runner') or {}).get('warmed') for side in 'je')
    return 'yes' if j and e else 'no' if not j and not e else 'javac only' if j else f'{NAME} only'


def runs(row):
    return f"{row['j'].get('runs', '?')} / {row['e'].get('runs', '?')}"


def classes(row):
    """The classes produced by both compilers. ECJ makes a few classes less than javac (synthetic ones), so only a large
    difference, over 10 %, may mean that they did not do the same work."""
    j, e = row['j'].get('classes'), row['e'].get('classes')
    return '–' if not j or not e else f'{j} / {e} ⚠️' if abs(j - e) > 0.1 * max(j, e) else f'{j} / {e}'


ICON = {'javac': '🟦 javac', 'ECJ': f'🟧 {NAME}', 'tie': '⚪ tie'}
print(f'## Performance: javac against {NAME} `{ecj}`\n')
if PROFILED_NOTE:
    print(f'⚠️ {PROFILED_NOTE}\n')
if rows:
    print(f"**{len(rows)} projects compared** · 🟦 javac faster: **{wins['javac']}** · 🟧 {NAME} faster: **{wins['ECJ']}** · "
          f"⚪ tie (±{TIE:.0%}): **{wins['tie']}**  ")
    print(f'Overall (geometric mean, {NAME} against javac): ' + ' · '.join(
        f'{title.lower()} {pct(geo[k])}' for k, title, *_ in shown) + '\n')
    if speed_rows:
        print(f'| Speed | Projects | javac total | {NAME} total | Median javac / {NAME} | At least 3× |\n|---|--:|--:|--:|--:|--:|')
        for title, figures in speed_rows:
            print(f"| {title} | {figures['projects']} | {figures['javac']:.1f} s | {figures['other']:.1f} s | {figures['median']:.3f}× | {figures['three']} |")
        print(f'\n{COMPILE_NOTE}\n')
    if PAIR_NOTE:
        print(f'{PAIR_NOTE}\n')
    print(f'A negative figure means {NAME} needs less than javac (time, memory, GC), so lower is better for {NAME}.')
    print('Fastest = the compile time of the compiler plugin when it was measured (Time of: compile), else the wall time of the whole build (Time of: build).')
    print(f'Each figure is the median of the measured builds (Runs: javac / {NAME}); the classes produced tell whether both did the same work (⚠️: more than 10 % apart; ECJ makes a few classes less than javac).\n')
    print(f'| Project | Fastest | Time of | Warm-up | Runs | javac time | {NAME} time | ' + ' | '.join(t for _, t, *_ in shown) + f' | Classes (javac / {NAME}) |')
    print('|---|---|---|---|---|--:|--:|' + '--:|' * len(shown) + '--:|')
    for row in rows:
        r = row['r']
        sc = row['score']
        print(f"| {row['name']} | {ICON[row['winner']]} | {'compile' if sc == 'compile_s' else 'build'} | {warm(row)} | {runs(row)} | {row['j'][sc]:.1f} s | {row['e'][sc]:.1f} s | "
              + ' | '.join(f"{pct(r[k])} {ICON[verdict(row['j'], row['e'], k)][0] if verdict(row['j'], row['e'], k) != 'tie' else ''}" if k in r else '–'
                            for k, *_ in shown) + f" | {classes(row)} |")
if skipped:
    print(f"\nNot compared (a build failed or was not run): {', '.join(skipped)}")
if suspects:
    print(f"\n⚠️ Suspect: a successful build that produced no class files (not compared): {', '.join(sorted(suspects))}")

if cpu_rows:
    print(f'\n### Machines\n\n{len(same_cpu)} of the {len(both)} projects compared with a known machine ran on the same CPU model with both compilers, '
          f'{len(same_machine)} on the same machine.\n')
    print(f'| CPU | javac jobs | {NAME} jobs | Benchmark (median, lower is faster) |\n|---|--:|--:|--:|')
    for name, javac_jobs, other_jobs, seconds in cpu_rows:
        print(f"| {name} | {javac_jobs} | {other_jobs} | {f'{seconds:.3f} s' if seconds else '–'} |")
    if machine_notes:
        print('\n⚠️ Slow or unstable machines: ' + '; '.join(machine_notes))

# ---- HTML report ----
if html_path:
    def fmt(value, decimals):
        return f'{value:,.{decimals}f}'.replace(',', '\u202f')

    span = max([abs(math.log2(row['r'][row['score']])) for row in rows] + [0.5])

    def bar(row):
        """Centered bar: left of the axis ECJ is faster, right of it javac is faster (log scale: 2x either way is symmetric)."""
        r = row['r'][row['score']]
        width = min(abs(math.log2(r)) / span, 1) * 50
        side = 'ecj' if r < 1 else 'javac'
        style = f'right:50%;width:{width:.1f}%' if r < 1 else f'left:50%;width:{width:.1f}%'
        return f'<span class="bar {side}" style="{style}"></span>'

    chart = ''.join(
        f'<div class="line" title="{html.escape(row["name"])}: javac {row["j"][row["score"]]:.1f} s, {NAME} {row["e"][row["score"]]:.1f} s">'
        f'<span class="name">{html.escape(row["name"])}</span>'
        f'<span class="track"><span class="axis"></span>{bar(row)}</span>'
        f'<span class="val">{pct(row["r"][row["score"]])}</span></div>' for row in rows)

    def count(row):
        """The number of collections (and of full ones) next to the GC pause time."""
        return f' · {row["j"].get("gc_count", 0)} / {row["e"].get("gc_count", 0)} GCs ({row["j"].get("gc_full", 0)} / {row["e"].get("gc_full", 0)} full)'

    def cell(row, key, decimals, unit):
        if key not in row['r']:
            return '<td>–</td>'
        j, e, v = row['j'][key], row['e'][key], verdict(row['j'], row['e'], key)
        cj = ' class="best j"' if v == 'javac' else ''
        ce = ' class="best e"' if v == 'ECJ' else ''
        return (f'<td><span{cj}>{fmt(j, decimals)}</span> <span class="sep">/</span> <span{ce}>{fmt(e, decimals)}</span> '
                f'<small>{unit}</small><br><small class="delta">{pct(row["r"][key])}{count(row) if key == "gc_pause_total_ms" else ""}</small></td>')

    body = ''.join(
        f'<tr><th scope="row">{html.escape(row["name"])}</th>'
        f'<td><span class="chip {row["winner"]}">{NAME if row["winner"] == "ECJ" else row["winner"]}</span></td>'
        f'<td>{"compile" if row["score"] == "compile_s" else "build"}</td><td>{warm(row)}</td><td>{runs(row)}</td>'
        + ''.join(cell(row, k, d, u) for k, _, u, d in shown) + f'<td>{classes(row)}</td></tr>' for row in rows)
    head_cells = ''.join(f'<th>{t}</th>' for _, t, *_ in shown)
    overall = ''.join(f'<div class="stat"><b>{pct(geo[k])}</b><span>{t.lower()}</span></div>' for k, t, *_ in shown) if rows else ''
    skipped_note = (f'<p class="note">Not compared (a build failed or was not run): {html.escape(", ".join(skipped))}.</p>'
                    if skipped else '')
    skipped_note += (f'<p class="note">⚠️ Suspect: a successful build that produced no class files (not compared): '
                     f'{html.escape(", ".join(sorted(suspects)))}.</p>' if suspects else '')
    speed_table = (f'<h2>Speed, javac time divided by {NAME} time</h2><div class="card scroll"><table><thead><tr><th>Metric</th><th>Projects</th>'
                   f'<th>javac total</th><th>{NAME} total</th><th>Median</th><th>At least 3×</th></tr></thead><tbody>'
                   + ''.join(f'<tr><th scope="row">{title}</th><td>{figures["projects"]}</td><td>{fmt(figures["javac"], 1)} s</td>'
                             f'<td>{fmt(figures["other"], 1)} s</td><td>{figures["median"]:.3f}×</td><td>{figures["three"]}</td></tr>'
                             for title, figures in speed_rows)
                   + f'</tbody></table></div><p class="note">{COMPILE_NOTE} {PAIR_NOTE}</p>') if speed_rows else ''
    machine_table = (f'<h2>Machines</h2><div class="card scroll"><table><thead><tr><th>CPU</th><th>javac jobs</th><th>{NAME} jobs</th>'
                     '<th>Benchmark (median, lower is faster)</th></tr></thead><tbody>'
                     + ''.join(f'<tr><th scope="row">{html.escape(name)}</th><td>{javac_jobs}</td><td>{other_jobs}</td>'
                               f'<td>{f"{seconds:.3f} s" if seconds else "–"}</td></tr>' for name, javac_jobs, other_jobs, seconds in cpu_rows)
                     + '</tbody></table></div>'
                     + (f'<p class="note">⚠️ Slow or unstable machines: {html.escape("; ".join(machine_notes))}</p>' if machine_notes else '')) if cpu_rows else ''
    pathlib.Path(html_path).write_text(f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>javac against {NAME}</title>
<style>
:root {{ color-scheme: light dark; --bg:#fcfcfb; --card:#ffffff; --line:#e4e3df; --ink:#0b0b0b; --ink2:#52514e; --ink3:#6b6a66;
  --javac:#2a78d6; --ecj:#eb6834; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#1a1a19; --card:#222221; --line:#36352f; --ink:#f0efec; --ink2:#c3c2b7;
  --ink3:#9b9a92; --javac:#3987e5; --ecj:#d95926; }} }}
* {{ box-sizing: border-box; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif; }}
main {{ max-width:1000px; margin:0 auto; padding:32px 16px 64px; }}
h1 {{ font-size:26px; margin:0 0 4px; }} h2 {{ font-size:16px; margin:36px 0 12px; }}
.sub {{ color:var(--ink2); margin:0 0 24px; }}
.stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:12px; }}
.stat {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px 16px; display:flex; flex-direction:column; }}
.stat b {{ font-size:26px; font-variant-numeric:tabular-nums; }} .stat span {{ color:var(--ink2); font-size:13px; }}
.stat.j b {{ color:var(--ink); border-left:4px solid var(--javac); padding-left:8px; }}
.stat.e b {{ color:var(--ink); border-left:4px solid var(--ecj); padding-left:8px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px; }}
.legend {{ display:flex; gap:16px; flex-wrap:wrap; color:var(--ink2); font-size:13px; margin-bottom:12px; }}
.legend i {{ display:inline-block; width:12px; height:12px; border-radius:3px; margin-right:6px; vertical-align:-1px; }}
.line {{ display:grid; grid-template-columns:150px 1fr 60px; align-items:center; gap:8px; padding:4px 0; }}
.name {{ font-size:13px; text-align:right; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.track {{ position:relative; height:18px; }} .axis {{ position:absolute; left:50%; top:-3px; bottom:-3px; width:1px; background:var(--ink3); }}
.bar {{ position:absolute; top:3px; bottom:3px; min-width:2px; }}
.bar.ecj {{ background:var(--ecj); border-radius:4px 0 0 4px; }} .bar.javac {{ background:var(--javac); border-radius:0 4px 4px 0; }}
.val {{ font-size:13px; font-variant-numeric:tabular-nums; color:var(--ink2); }}
.axislabels {{ display:grid; grid-template-columns:150px 1fr 60px; gap:8px; font-size:12px; color:var(--ink3); }}
.axislabels div {{ display:flex; justify-content:space-between; }}
.scroll {{ overflow-x:auto; }} table {{ border-collapse:collapse; width:100%; font-variant-numeric:tabular-nums; }}
th,td {{ padding:8px 10px; border-bottom:1px solid var(--line); text-align:right; white-space:nowrap; vertical-align:top; }}
th:first-child,td:first-child {{ text-align:left; }} thead th {{ font-size:12px; color:var(--ink2); font-weight:600; }}
tbody th {{ font-weight:600; }}
.best {{ font-weight:700; }} .best.j {{ box-shadow:inset 0 -3px 0 var(--javac); }} .best.e {{ box-shadow:inset 0 -3px 0 var(--ecj); }}
.sep,small {{ color:var(--ink3); }} .delta {{ font-size:12px; }}
.chip {{ display:inline-block; padding:1px 10px; border-radius:99px; font-size:12px; font-weight:600; border:1px solid var(--line); }}
.chip.javac {{ border-color:var(--javac); }} .chip.ECJ {{ border-color:var(--ecj); }}
.note {{ color:var(--ink2); font-size:13px; }}
@media (max-width:560px) {{ .line,.axislabels {{ grid-template-columns:96px 1fr 48px; }} }}
</style></head><body><main>
<h1>javac against {NAME}</h1>
<p class="sub">Each project is built with javac (its own ECJ compiler plugins switched to javac) and with the {NAME} <code>{html.escape(ecj)}</code>; builds are measured after a warm-up build (median of 3 for the short ones).</p>
<div class="stats">
  <div class="stat j"><b>{wins["javac"]}</b><span>projects where javac is faster</span></div>
  <div class="stat e"><b>{wins["ECJ"]}</b><span>projects where {NAME} is faster</span></div>
  <div class="stat"><b>{wins["tie"]}</b><span>ties (within {TIE:.0%})</span></div>
</div>
<h2>Speed of the compiler (compile time, else wall time), {NAME} compared with javac</h2>
<div class="card">
  <div class="legend"><span><i style="background:var(--ecj)"></i>{NAME} faster</span><span><i style="background:var(--javac)"></i>javac faster</span>
  <span>logarithmic scale: 2× either way is the same length</span></div>
  {chart}
  <div class="axislabels"><span></span><div><span>← {NAME} faster</span><span>javac faster →</span></div><span></span></div>
</div>
<h2>Overall, {NAME} compared with javac (geometric mean; negative: {NAME} needs less)</h2>
<div class="stats">{overall}</div>
{speed_table}
{machine_table}
<h2>All metrics (javac / {NAME}, the better one underlined; lower is better)</h2>
<div class="card scroll"><table><thead><tr><th>Project</th><th>Fastest</th><th>Time of</th><th>Warm-up</th><th>Runs</th>{head_cells}<th>Classes</th></tr></thead><tbody>{body}</tbody></table></div>
{skipped_note}
{f'<p class="note">⚠️ {html.escape(PROFILED_NOTE)}</p>' if PROFILED_NOTE else ''}
<p class="note">Warm-up: <em>yes</em> for the results of the older runs, measured offline after a first build that downloaded the dependencies;
<em>no</em> means one build, whose time includes the downloads that are not cached.</p>
<p class="note">Runs: javac / {NAME} builds measured. The builds run with
<code>-Xms4g -Xmx4g -XX:+UseG1GC</code>. Compile time is the time spent in the compiler plugin alone. Classes: the number of class files produced
(⚠️: more than 10 % apart; ECJ makes a few less than javac, javac adds synthetic classes).</p>
<p class="note">Shared CI runners are noisy: differences under {TIE:.0%} are a tie, read the rest as a trend.</p>
</main></body></html>
''')
