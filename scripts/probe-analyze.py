import base64, collections, gzip, json, multiprocessing, pathlib, re, sys
C = collections.Counter
def nid(d): return d.replace('-', '').upper()[:32]
def analyze(path):
    p = json.loads(gzip.open(path).read()); libs = p.get('libs', [])
    side = path.with_suffix('.syms.json'); tables = {}
    if side.is_file():
        d = json.loads(side.read_text()); st = d.get('string_table', [])
        for l in d.get('data', []):
            t = l.get('symbol_table', [])
            tables[(l.get('debug_name'), nid(l.get('debug_id', '')))] = {r: st[t[i]['symbol']] for r, i in l.get('known_addresses', [])}
    o = {k: C() for k in ('leaflib', 'leaf', 'incl', 'near', 'pair', 'proc', 'mod')}; total = 0.0; up = 0.0
    shared = p.get('shared', {}).get('stringArray')
    for th in p.get('threads', []):
        s, dl = th['samples'], th['samples'].get('threadCPUDelta')
        if not isinstance(dl, list): continue
        strs = th.get('stringArray', shared) or []
        fr, fu, rs, sk = th['frameTable'], th['funcTable'], th['resourceTable'], th['stackTable']
        cache = {}
        def info(f):
            if f in cache: return cache[f]
            fn = fr['func'][f]; r = fu['resource'][fn]; lib = ''
            li = rs['lib'][r] if r is not None and r >= 0 else None
            name = strs[fu['name'][fn]]
            if li is not None and 0 <= li < len(libs):
                lib = libs[li].get('debugName') or libs[li].get('name')
                a = fr['address'][f]
                name = tables.get((lib, nid(libs[li].get('breakpadId', ''))), {}).get(a, name)
            m = 'merapi' in lib
            if not m and (name.startswith('fun_') or name.startswith('0x')): name = (lib or 'JIT') + '!' + (name if lib else '')
            cache[f] = (name[:160], lib or 'JIT/none', m); return cache[f]
        w = C()
        for st_, v in zip(s['stack'], dl):
            if st_ is not None and v: w[st_] += v; total += v
        for st_, v in w.items():
            frames = []; x = st_
            while x is not None: frames.append(info(sk['frame'][x])); x = sk['prefix'][x]
            if not any(f[2] for f in frames): continue
            leaf = frames[0]
            # a call back from Merapi into the JVM (annotation processors)
            i = next(i for i, f in enumerate(frames) if f[2])
            if any(f[1].startswith('jvm') or f[1] == 'JIT/none' for f in frames[:i]):
                up += v; o['near']['UPCALL ' + next((f[0] for f in frames if f[2] and f[0].startswith(('merapi_', 'Java_'))), '?')] += v; continue
            o['proc'][th.get('processName', '') + ' | ' + re.sub(r'[\d<>]+', '#', th.get('name', ''))[:60]] += v
            o['leaflib'][leaf[1]] += v; o['leaf'][leaf[1] + '|' + leaf[0]] += v
            for n in {f[0] for f in frames if f[2]}: o['incl'][n] += v
            near = next((f[0] for f in frames if f[2] and re.match(r'(<|&|\w+\$<)*merapi_', f[0])), next((f[0] for f in frames if f[2]), '?'))
            o['near'][near] += v
            o['mod']['::'.join(re.sub(r'<.*', '', near).split('::')[:2])] += v
            if not leaf[0].startswith('merapi_'): o['pair'][leaf[0][:90] + ' <- ' + near] += v
    return path.parent.name, total, up, {k: dict(c) for k, c in o.items()}
def safe(path):
    try: return analyze(path)
    except Exception as e: return path.parent.name, 0, 0, {'error': f'{type(e).__name__}: {e}'}
if __name__ == '__main__':
    out = {'projects': {}, 'errors': []}; agg = collections.defaultdict(C)
    paths = sorted(pathlib.Path(sys.argv[1]).rglob('*.json.gz'))
    with multiprocessing.Pool(3, maxtasksperchild=8) as pool:
        for name, total, up, o in pool.imap_unordered(safe, paths):
            if 'error' in o: out['errors'].append((name, o['error'])); continue
            out['projects'][name] = (total, up, sum(o['leaflib'].values()), dict(C(o['mod']).most_common(12)))
            for k, c in o.items(): agg[k].update(c)
    for k, c in agg.items(): out[k] = dict(c.most_common(4000))
    b = base64.b64encode(gzip.compress(json.dumps(out).encode())).decode()
    print(len(paths), 'profiles', out['errors'][:5])
    for i in range(0, len(b), 8000): print('B64:' + b[i:i + 8000])
