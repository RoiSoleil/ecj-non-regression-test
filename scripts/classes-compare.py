#!/usr/bin/env python3
import collections
import functools
import hashlib
import pathlib
import re
import struct
import sys

sys.setrecursionlimit(10000)
ACCESS = re.compile(r'access\$\d+$')
NEGATED = {153: 154, 154: 153, 155: 156, 156: 155, 157: 158, 158: 157, 159: 160, 160: 159, 161: 162, 162: 161,
           163: 164, 164: 163, 165: 166, 166: 165, 198: 199, 199: 198}
GOTO, JSR, GOTO_W, JSR_W, LDC, LDC_W = 167, 168, 200, 201, 18, 19
OPERANDS = {**{op: 1 for op in (16, 18, 188, *range(21, 26), *range(54, 59), 169)},
            **{op: 2 for op in (17, 19, 20, 132, *range(178, 185), 187, 189, 192, 193)}, 185: 4, 186: 4, 197: 3}
POOLED = {18, 19, 20, *range(178, 188), 189, 192, 193, 197}
DEBUG = {'LineNumberTable': 'line numbers', 'LocalVariableTable': 'local variable table',
         'LocalVariableTypeTable': 'local variable type table'}


class Reader:
    def __init__(self, data, offset=0):
        self.data, self.offset = data, offset

    def take(self, code):
        value = struct.unpack_from('>' + code, self.data, self.offset)[0]
        self.offset += struct.calcsize(code)
        return value

    def u1(self):
        return self.take('B')

    def u2(self):
        return self.take('H')

    def u4(self):
        return self.take('I')

    def many(self, item):
        return [item() for _ in range(self.u2())]


class ClassFile:
    def __init__(self, data, name=lambda owner, member, descriptor: member):
        self.rename = name
        reader = self.reader = Reader(data)
        if reader.u4() != 0xCAFEBABE:
            raise ValueError('not a class file')
        self.version = (reader.u2(), reader.u2())[::-1]
        self.pool = [None]
        count = reader.u2()
        while len(self.pool) < count:
            tag = reader.u1()
            if tag == 1:
                length = reader.u2()
                value = data[reader.offset:reader.offset + length].decode('utf-8', 'surrogateescape')
                reader.offset += length
            elif tag in (3, 4):
                value = reader.take('i')
            elif tag in (5, 6):
                value = reader.take('q')
            elif tag in (7, 8, 16, 19, 20):
                value = reader.u2()
            elif tag == 15:
                value = (reader.u1(), reader.u2())
            elif tag in (9, 10, 11, 12, 17, 18):
                value = (reader.u2(), reader.u2())
            else:
                raise ValueError(f'constant pool tag {tag}')
            self.pool.append((tag, value))
            if tag in (5, 6):
                self.pool.append(None)
        self.access = reader.u2()
        self.name = self.constant(reader.u2())[1]
        self.superclass = self.constant(reader.u2())
        self.interfaces = reader.many(lambda: self.constant(reader.u2()))
        fields, methods = [], []
        for members in (fields, methods):
            for _ in range(reader.u2()):
                access, member, descriptor = reader.u2(), self.utf8(reader.u2()), self.utf8(reader.u2())
                members.append((access, member, descriptor, self.raw_attributes(reader)))
        raw = self.raw_attributes(reader)
        self.bootstrap = []
        for attribute, content in raw:
            if attribute == 'BootstrapMethods':
                table = Reader(content)
                self.bootstrap = table.many(lambda: (table.u2(), table.many(table.u2)))
        self.raw_fields, self.raw_methods, self.raw = fields, methods, raw

    def raw_attributes(self, reader):
        result = []
        for _ in range(reader.u2()):
            name, length = self.utf8(reader.u2()), reader.u4()
            result.append((name, reader.data[reader.offset:reader.offset + length]))
            reader.offset += length
        return result

    def utf8(self, index):
        return self.pool[index][1] if index else None

    def constant(self, index, depth=0):
        if not index:
            return None
        tag, value = self.pool[index]
        if tag in (1, 3, 4, 5, 6):
            return tag, value
        if tag in (7, 8, 16, 19, 20):
            return tag, self.utf8(value)
        if tag == 12:
            return tag, self.utf8(value[0]), self.utf8(value[1])
        if tag in (9, 10, 11):
            owner = self.constant(value[0])[1]
            _, member, descriptor = self.constant(value[1])
            return tag, owner, self.rename(owner, member, descriptor), descriptor
        if tag == 15:
            return tag, value[0], self.constant(value[1], depth)
        method, arguments = self.bootstrap[value[0]]
        if depth > 20:
            return tag, 'recursive'
        return (tag, self.constant(value[1]), self.constant(method, depth + 1),
                tuple(self.constant(argument, depth + 1) for argument in arguments))

    def instructions(self, code):
        result, offset = [], 0
        while offset < len(code):
            start, op = offset, code[offset]
            offset += 1
            if op == 196:
                wide = code[offset]
                size = 5 if wide == 132 else 3
                result.append((start, wide, tuple(struct.unpack('>' + 'H' * ((size - 1) // 2), code[offset + 1:offset + size])), ()))
                offset += size
            elif op in (170, 171):
                offset = (offset + 3) & ~3
                default = start + struct.unpack_from('>i', code, offset)[0]
                if op == 170:
                    low, high = struct.unpack_from('>ii', code, offset + 4)
                    offset += 12
                    targets = [start + target for target in struct.unpack_from(f'>{high - low + 1}i', code, offset)]
                    offset += 4 * len(targets)
                    keys = tuple(range(low, high + 1))
                else:
                    count = struct.unpack_from('>i', code, offset + 4)[0]
                    offset += 8
                    pairs = struct.unpack_from(f'>{2 * count}i', code, offset)
                    offset += 8 * count
                    keys, targets = pairs[::2], [start + target for target in pairs[1::2]]
                result.append((start, op, tuple(keys), (default, *targets)))
            elif 153 <= op <= 168 or op in (198, 199):
                result.append((start, op, (), (start + struct.unpack_from('>h', code, offset)[0],)))
                offset += 2
            elif op in (GOTO_W, JSR_W):
                result.append((start, op, (), (start + struct.unpack_from('>i', code, offset)[0],)))
                offset += 4
            else:
                size = OPERANDS.get(op, 0)
                operand = code[offset:offset + size]
                if op in POOLED:
                    index = operand[0] if op == LDC else struct.unpack_from('>H', operand)[0]
                    operand = (self.constant(index), *operand[2:])
                offset += size
                result.append((start, op, tuple(operand), ()))
        return result

    def code(self, content, families, seen, method):
        reader = Reader(content)
        stack, variables, length = reader.u2(), reader.u2(), reader.u4()
        raw = self.instructions(content[reader.offset:reader.offset + length])
        reader.offset += length
        handlers = reader.many(lambda: (reader.u2(), reader.u2(), reader.u2(), self.constant(reader.u2())))
        attributes = self.raw_attributes(reader)
        frames = [self.frames(value, self.initial(*method)) for name, value in attributes if name == 'StackMapTable']
        fat = any(op == GOTO_W for _, op, _, _ in raw)
        seen['goto_w'] += fat
        entered = {target for _, _, _, targets in raw for target in targets} | {value for entry in handlers for value in entry[:3]}
        kept, dropped = [], {}
        index = 0
        while index < len(raw):
            start, op, operand, targets = raw[index]
            if op in NEGATED and index + 2 < len(raw) and raw[index + 1][1] in (GOTO, GOTO_W) and targets[0] == raw[index + 2][0] \
                    and raw[index + 1][0] not in entered and seen['fat pair']:
                dropped[raw[index + 1][0]] = start
                kept.append((start, NEGATED[op], operand, raw[index + 1][3]))
                index += 2
                continue
            kept.append((start, op, operand, targets))
            index += 1
        position = {start: number for number, (start, _, _, _) in enumerate(kept)}
        position[length] = len(kept)
        at = lambda offset: position.get(offset, ('inside', position.get(dropped.get(offset)), offset if offset not in dropped else 0))
        body = []
        for start, op, operand, targets in kept:
            if op in (LDC, LDC_W):
                seen['ldc_w'] += op == LDC_W
                op = LDC
            op = {GOTO_W: GOTO, JSR_W: JSR}.get(op, op)
            body.append((op, operand, tuple(at(target) for target in targets)))
        rest = {}
        for name, value in attributes:
            if name in DEBUG:
                families.setdefault(DEBUG[name], []).append(value if name == 'LineNumberTable' else self.variables(value))
            elif name != 'StackMapTable':
                rest[name] = self.attribute(name, value, at)
        reached = {target for _, _, targets in body for target in targets} | {at(entry[2]) for entry in handlers}
        reached |= {number + 1 for number, (op, _, _) in enumerate(body) if op == GOTO or 169 <= op <= 177 or op == 191}
        kept_frames = []
        for expanded, encoding in frames:
            families.setdefault('stack map encoding', []).append(encoding)
            kept_frames += [(at(offset), *(tuple(self.verification(item, at) for item in items) for items in (local, operands)))
                            for offset, local, operands in expanded if not seen['fat pair'] or at(offset) in reached]
        return {'max stack': stack, 'max locals': variables, 'instructions': body,
                'exception table': [(at(a), at(b), at(c), kind) for a, b, c, kind in handlers],
                'stack map': kept_frames, 'code attributes': rest}

    def variables(self, value):
        reader = Reader(value)
        return tuple(reader.many(lambda: (reader.u2(), reader.u2(), self.utf8(reader.u2()), self.utf8(reader.u2()), reader.u2())))

    def verification(self, item, at):
        return (item[0], at(item[1])) if item[0] == 8 else item

    def initial(self, access, name, descriptor):
        local = [] if access & 8 else [(6,)] if name == '<init>' and self.name != 'java/lang/Object' else [(7, (7, self.name))]
        for kind in re.findall(r'\[*(?:L[^;]+;|[BCDFIJSZ])', descriptor[1:descriptor.index(')')]):
            local.append({'D': (3,), 'J': (4,), 'F': (2,)}.get(kind, (1,)) if len(kind) == 1 else (7, (7, kind[1:-1] if kind[0] == 'L' else kind)))
        return tuple(local)

    def frames(self, value, local):
        reader = Reader(value)

        def item():
            tag = reader.u1()
            return (tag, self.constant(reader.u2())) if tag == 7 else (tag, reader.u2()) if tag == 8 else (tag,)
        offset, result, encoding = -1, [], []
        for _ in range(reader.u2()):
            kind = reader.u1()
            encoding.append(kind)
            stack = ()
            if kind < 64:
                delta = kind
            elif kind < 128:
                delta, stack = kind - 64, (item(),)
            else:
                delta = reader.u2()
                if kind == 247:
                    stack = (item(),)
                elif kind < 251:
                    local = local[:-(251 - kind)]
                elif kind == 255:
                    local, stack = tuple(reader.many(item)), tuple(reader.many(item))
                elif kind > 251:
                    local += tuple(item() for _ in range(kind - 251))
            offset += delta + 1
            result.append((offset, local, stack))
        return result, tuple(encoding)

    def element(self, reader):
        tag = chr(reader.u1())
        if tag == 'e':
            return tag, self.utf8(reader.u2()), self.utf8(reader.u2())
        if tag == 'c':
            return tag, self.utf8(reader.u2())
        if tag == '@':
            return tag, self.annotation(reader)
        if tag == '[':
            return tag, tuple(reader.many(lambda: self.element(reader)))
        return tag, self.constant(reader.u2())

    def annotation(self, reader):
        return self.utf8(reader.u2()), tuple(reader.many(lambda: (self.utf8(reader.u2()), self.element(reader))))

    def type_annotation(self, reader, at):
        target = reader.u1()
        if target in (0x00, 0x01, 0x16):
            info = reader.u1()
        elif target in (0x11, 0x12):
            info = reader.u1(), reader.u1()
        elif target in (0x10, 0x17, 0x42):
            info = reader.u2()
        elif target in (0x40, 0x41):
            def local():
                start, length, slot = reader.u2(), reader.u2(), reader.u2()
                return at(start), at(start + length), slot
            info = tuple(reader.many(local))
        elif 0x43 <= target <= 0x46:
            info = at(reader.u2())
        elif 0x47 <= target <= 0x4B:
            info = at(reader.u2()), reader.u1()
        else:
            info = ()
        path = tuple((reader.u1(), reader.u1()) for _ in range(reader.u1()))
        return target, info, path, self.annotation(reader)

    def attribute(self, name, value, at=lambda offset: offset):
        reader = Reader(value)
        if name in ('Signature', 'SourceFile'):
            return self.utf8(reader.u2())
        if name in ('ConstantValue', 'ModuleMainClass', 'NestHost'):
            return self.constant(reader.u2())
        if name in ('Exceptions', 'NestMembers', 'PermittedSubclasses', 'ModulePackages'):
            return reader.many(lambda: self.constant(reader.u2()))
        if name == 'InnerClasses':
            return reader.many(lambda: (self.constant(reader.u2()), self.constant(reader.u2()), self.utf8(reader.u2()), reader.u2()))
        if name == 'EnclosingMethod':
            return self.constant(reader.u2()), self.constant(reader.u2())
        if name == 'MethodParameters':
            return [(self.utf8(reader.u2()), reader.u2()) for _ in range(reader.u1())]
        if name in ('RuntimeVisibleAnnotations', 'RuntimeInvisibleAnnotations'):
            return reader.many(lambda: self.annotation(reader))
        if name in ('RuntimeVisibleParameterAnnotations', 'RuntimeInvisibleParameterAnnotations'):
            return [reader.many(lambda: self.annotation(reader)) for _ in range(reader.u1())]
        if name in ('RuntimeVisibleTypeAnnotations', 'RuntimeInvisibleTypeAnnotations'):
            return reader.many(lambda: self.type_annotation(reader, at))
        if name == 'AnnotationDefault':
            return self.element(reader)
        if name == 'Record':
            return reader.many(lambda: (self.utf8(reader.u2()), self.utf8(reader.u2()),
                                        [(key, self.attribute(key, content)) for key, content in self.raw_attributes(reader)]))
        if name == 'Module':
            module = self.constant(reader.u2()), reader.u2(), self.utf8(reader.u2())
            requires = reader.many(lambda: (self.constant(reader.u2()), reader.u2(), self.utf8(reader.u2())))
            opened = [reader.many(lambda: (self.constant(reader.u2()), reader.u2(), reader.many(lambda: self.constant(reader.u2()))))
                      for _ in range(2)]
            uses = reader.many(lambda: self.constant(reader.u2()))
            provides = reader.many(lambda: (self.constant(reader.u2()), reader.many(lambda: self.constant(reader.u2()))))
            return module, requires, opened, uses, provides
        if name == 'BootstrapMethods':
            return [(self.constant(method), tuple(self.constant(argument) for argument in arguments)) for method, arguments in self.bootstrap]
        return value.hex()


class Side:
    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.names = {}

    @functools.lru_cache(maxsize=64)
    def owner(self, output, name):
        for path in (self.root / output / f'{name}.class', self.root / output.replace('test-classes', 'classes') / f'{name}.class'):
            if path.is_file():
                return ClassFile(path.read_bytes())
        return None

    def canonical(self, output, owner, member, descriptor, active=()):
        if not ACCESS.match(member):
            return member
        if active:
            return self.accessor(output, owner, member, descriptor, active)
        key = output, owner, member, descriptor
        if key not in self.names:
            self.names[key] = self.accessor(*key, active)
        return self.names[key]

    def accessor(self, output, owner, member, descriptor, active):
        if (owner, member) in active:
            return 'access$recursive'
        file = self.owner(output, owner)
        method = file and next((m for m in file.raw_methods if m[1] == member and m[2] == descriptor and m[0] & 0x1000), None)
        if not method:
            return member
        rename, file.rename = file.rename, lambda o, m, d: self.canonical(output, o, m, d, active + ((owner, member),))
        try:
            code = next(content for name, content in method[3] if name == 'Code')
            body = file.code(code, {}, collections.Counter({'fat pair': 1}), method[:3])
        finally:
            file.rename = rename
        return 'access$' + hashlib.sha256(repr((method[0], descriptor, body)).encode()).hexdigest()[:12]

    def model(self, data, output, fat):
        families, seen, names = {}, collections.Counter({'fat pair': fat}), set()

        def rename(owner, member, descriptor):
            name = self.canonical(output, owner, member, descriptor)
            if name != member:
                names.add((owner, member, name))
            return name
        file = ClassFile(data, rename)
        kept = {'version': file.version, 'class flags': file.access, 'class name': file.name, 'superclass': file.superclass, 'interfaces': file.interfaces}

        def attributes(raw, where, method=None):
            order = [name for name, _ in raw if name not in DEBUG]
            families.setdefault('Deprecated position', []).append((where, tuple(order)))
            families.setdefault('attribute order', []).append((where, tuple(name for name in order if name != 'Deprecated')))
            result = {}
            for name, content in raw:
                if name == 'Code':
                    local = {}
                    result.update(file.code(content, local, seen, method))
                    for family, values in local.items():
                        families.setdefault(family, []).append((where, tuple(values)))
                elif name == 'InnerClasses':
                    entries = file.attribute(name, content)
                    families.setdefault('InnerClasses order', []).append(tuple(entries))
                    result[name] = sorted(entries, key=repr)
                else:
                    result[name] = file.attribute(name, content)
            return result
        for kind, members in (('field', file.raw_fields), ('method', file.raw_methods)):
            table, order = {}, []
            for access, member, descriptor, raw in members:
                name = file.rename(file.name, member, descriptor)
                key = f'{name}{"" if kind == "method" else " "}{descriptor}'
                while key in table:
                    key += "'"
                table[key] = {'flags': access, **attributes(raw, key, (access, member, descriptor))}
                order.append(key)
            kept[f'{kind}s'] = table
            if kind == 'field':
                kept['field order'] = order
            else:
                kept['method order'] = [key for key in order if not key.startswith('access$')]
        kept['attributes'] = attributes(file.raw, 'class')
        constants = collections.Counter(repr(file.constant(index)) for index, entry in enumerate(file.pool)
                                        if entry and entry[0] not in (1, 12))
        kept['constants'] = constants
        families['access$ numbering'] = names
        families['ldc width'], families['goto_w'] = seen['ldc_w'], seen['goto_w']
        families['constant pool order'] = [entry for entry in file.pool]
        return kept, families, seen


def cleaned(value):
    text = re.sub(r'\s+', ' ', value if isinstance(value, str) else repr(value))
    return re.sub(r"'(metafactory|altMetafactory|makeConcatWithConstants)', '\(Ljava/lang/invoke/MethodHandles\$Lookup;[^']*'", r"'\1'", text)


def short(value):
    return cleaned(value)[:700]


def shown(left, right):
    one, two = cleaned(left), cleaned(right)
    start = max(0, next((index for index, (a, b) in enumerate(zip(one, two)) if a != b), min(len(one), len(two))) - 120)
    return [('...' if start else '') + text[start:start + 500] for text in (one, two)]


def code_detail(left, right):
    label = lambda item: f'{item[0]} {item[1]}'
    one, two = (collections.Counter(label(item) for item in side) for side in (left, right))
    return {'only javac': [f'{count}x {short(key)}' for key, count in (one - two).items()][:8],
            'only merapi': [f'{count}x {short(key)}' for key, count in (two - one).items()][:8]}


def differences(left, right):
    result = []
    for key in ('version', 'class flags', 'class name', 'superclass', 'interfaces'):
        if left[key] != right[key]:
            result.append((key, '', shown(left[key], right[key])))
    for kind in ('field', 'method'):
        one, two = left[f'{kind}s'], right[f'{kind}s']
        for key in one.keys() ^ two.keys():
            member = one.get(key) or two.get(key)
            synthetic = 'synthetic ' if member['flags'] & 0x1000 else ''
            result.append((f'{synthetic}{kind} only {"javac" if key in one else "merapi"}', key, ''))
        for key in sorted(one.keys() & two.keys()):
            a, b = one[key], two[key]
            for part in sorted(a.keys() | b.keys()):
                if a.get(part) == b.get(part):
                    continue
                if part == 'instructions':
                    result.append((f'{kind} {part}', key, code_detail(a.get(part) or [], b.get(part) or [])))
                else:
                    result.append((f'{kind} {part}', key, shown(a.get(part), b.get(part))))
        if left[f'{kind} order'] != right[f'{kind} order'] and sorted(left[f'{kind} order']) == sorted(right[f'{kind} order']):
            result.append((f'{kind} order', '', ''))
    one, two = left['attributes'], right['attributes']
    for name in sorted(one.keys() | two.keys()):
        if one.get(name) != two.get(name):
            label = 'bootstrap duplicates' if name == 'BootstrapMethods' and set(map(repr, one.get(name) or [])) == set(map(repr, two.get(name) or [])) else name
            result.append((f'class {label}', '', shown(one.get(name), two.get(name))))
    if left['constants'] != right['constants'] and not result:
        result.append(('unused constants', [short(key) for key in left['constants'] - right['constants']][:8],
                       [short(key) for key in right['constants'] - left['constants']][:8]))
    return result


def compare(first, second, output, path):
    left_data, right_data = (first.root / path).read_bytes(), (second.root / path).read_bytes()
    if left_data == right_data:
        return [], []
    left, families, seen = first.model(left_data, output, 0)
    right, other, other_seen = second.model(right_data, output, 0)
    if seen['goto_w'] or other_seen['goto_w']:
        left, families, _ = first.model(left_data, output, 1)
        right, other, _ = second.model(right_data, output, 1)
    result = differences(left, right)
    changed = {family for family in families.keys() | other.keys() if families.get(family) != other.get(family)}
    if 'attribute order' in changed:
        changed.discard('Deprecated position')
        changed.discard('attribute order')
        common = lambda table: {where: order for where, order in table.get('attribute order', [])}
        one, two = common(families), common(other)
        moved = [where for where in one.keys() & two.keys() if one[where] != two[where] and sorted(one[where]) == sorted(two[where])]
        if moved:
            result.append(('attribute order', moved[:5], ''))
    if changed - {'constant pool order'}:
        changed.discard('constant pool order')
    if not result and not changed:
        result.append(('bytes', 'unexplained', ''))
    return result, sorted(changed)


if __name__ == '__main__':
    import json
    base = [pathlib.Path(argument) for argument in sys.argv[1:3]]
    for path in sorted(base[0].rglob('*.class')):
        relative = path.relative_to(base[0]).as_posix()
        if (base[1] / relative).is_file():
            match = re.match(r'(?:.*/)?(?:target/(?:test-)?classes|build/classes/[^/]+/[^/]+|out-java\.[^/]+)(?=/)', relative)
            found, names = compare(Side(base[0]), Side(base[1]), match.group(0) if match else '.', relative)
            if found or names:
                print(json.dumps({'class': relative, 'families': names, 'differences': found}))
