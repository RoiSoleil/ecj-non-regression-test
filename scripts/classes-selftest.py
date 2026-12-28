#!/usr/bin/env python3
import importlib.util
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('classes_compare', HERE / 'classes-compare.py')
comparator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(comparator)
BASE = '''
import java.util.function.*;
@interface Mark { String value() default "a"; }
class T<X extends Number> {
    static final int K = 1;
    @Deprecated static int f(int a, Object o) {
        try { if (a > 2) return ((String) o).length(); } catch (IllegalStateException e) { return 3; } finally { K(); }
        for (int i = 0; i < a; i++) { a += i * 5; }
        return a;
    }
    static void K() { }
    @Mark("a") java.util.List<String> g(Supplier<String> s) throws java.io.IOException { Supplier<Object> t = s::get; return t.get() == null ? null : java.util.List.of(); }
    enum E { A, B }
    static int h(E e) { switch (e) { case A: return 1; default: return 2; } }
}
'''
DETECTED = {
    'constant': ('i * 5', 'i * 6'), 'condition': ('i < a', 'i <= a'), 'jump': ('a > 2) return', 'a > 2 && a < 9) return'),
    'cast': ('((String) o).length()', '((CharSequence) o).length()'), 'caught type': ('IllegalStateException', 'IllegalArgumentException'),
    'method flag': ('static void K', 'private static void K'), 'annotation value': ('@Mark("a")', '@Mark("b")'),
    'annotation': ('@Mark("a")', ''), 'Deprecated': ('@Deprecated', ''), 'generic signature': ('java.util.List<String> g', 'java.util.List<Object> g'),
    'class signature': ('X extends Number', 'X'), 'throws': ('throws java.io.IOException', ''), 'method reference': ('s::get', 's::toString'),
    'constant field': ('int K = 1', 'int K = 2'), 'switch': ('case A: return 1', 'case B: return 1'), 'order of constants': ('A, B', 'B, A'),
    'finally': ('finally { K(); }', 'finally { }'),
}
ACCESS = '''
class Outer {
    private int a = 1, b = 2;
    class In { int x() { return a; } int y() { return b; } }
}
'''
FAT = 'class Fat {{ static int f(int n) {{ int r = 0; for (int i = 0; i {op} n; i++) {{ {body} }} return r; }} }}'.format


def compiled(root, source, *options):
    root.mkdir(parents=True)
    file = root / 'T.java'
    file.write_text(source)
    subprocess.run(['javac', '-nowarn', '-XDrawDiagnostics', '-d', str(root / 'classes'), *options, str(file)], check=True, capture_output=True)
    return root / 'classes'


def differences(one, two):
    first, second = comparator.Side(one), comparator.Side(two)
    names = {path.name for path in one.glob('*.class')} | {path.name for path in two.glob('*.class')}
    kinds, families = [], set()
    for name in sorted(names):
        if not (one / name).exists() or not (two / name).exists():
            kinds.append(('class only on one side', name))
            continue
        found, normalized = comparator.compare(first, second, '.', name)
        kinds += [(name, *item[:2]) for item in found]
        families |= set(normalized)
    return kinds, families


failures = []


def check(label, valid, shown):
    print('ok  ' if valid else 'FAIL', label, str(shown)[:200])
    if not valid:
        failures.append(label)


with tempfile.TemporaryDirectory() as directory:
    work = pathlib.Path(directory)
    base = compiled(work / 'base', BASE, '-g')
    kinds, families = differences(base, compiled(work / 'again', BASE, '-g'))
    check('two identical compilations', not kinds and not families, (kinds, families))
    kinds, families = differences(base, compiled(work / 'moved', '\n\n' + BASE, '-g'))
    check('other line numbers', not kinds and families == {'line numbers'}, (kinds, families))
    kinds, families = differences(base, compiled(work / 'nodebug', BASE, '-g:source'))
    check('no debug tables', not kinds and 'local variable table' in families, (kinds, families))
    for number, (label, (old, new)) in enumerate(DETECTED.items()):
        assert old in BASE, label
        kinds, families = differences(base, compiled(work / f'd{number}', BASE.replace(old, new, 1), '-g'))
        check(f'detected: {label}', bool(kinds), kinds[:2])
    old = ('--release', '8', '-g')
    outer = compiled(work / 'outer', ACCESS, *old)
    swapped = ACCESS.replace('int x() { return a; } int y() { return b; }', 'int y() { return b; } int x() { return a; }')
    kinds, families = differences(outer, compiled(work / 'swapped', swapped, *old))
    check('access$ numbering', {kind for _, kind, *_ in kinds} <= {'method order'} and 'access$ numbering' in families, (kinds, families))
    kinds, _ = differences(outer, compiled(work / 'wrong', ACCESS.replace('int y() { return b; }', 'int y() { return a; }'), *old))
    check('detected: other accessor', any(kind == 'method instructions' for _, kind, *_ in kinds), kinds)
    body = 'r += i * 1234567; ' * 5000
    fat = compiled(work / 'fat', FAT(op='<', body=body))
    kinds, _ = differences(fat, compiled(work / 'fatter', FAT(op='<=', body=body)))
    check('detected: condition of a goto_w', bool(kinds), kinds)
    kinds, _ = differences(fat, compiled(work / 'fat2', FAT(op='<', body=body)))
    check('the same goto_w', not kinds, kinds)
sys.exit(f'{len(failures)} failures: {failures}' if failures else 0)
