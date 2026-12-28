#!/usr/bin/env python3
import pathlib
import re
import sys

root, build = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])


def develocity(block):
    group = re.search(r'<groupId>\s*([^<\s]+)\s*</groupId>', block)
    artifact = re.search(r'<artifactId>\s*([^<\s]+)\s*</artifactId>', block)
    return bool(group and group.group(1) == 'com.gradle') or bool(artifact and 'develocity' in artifact.group(1).lower())


def rewrite(path, change):
    text = path.read_bytes().decode('utf-8', 'surrogateescape')
    changed = change(text)
    if changed != text:
        path.write_bytes(changed.encode('utf-8', 'surrogateescape'))
    return changed != text


removed = False
for extensions in {root / '.mvn/extensions.xml', build / '.mvn/extensions.xml'}:
    if extensions.is_file() and rewrite(extensions, lambda text: re.sub(
            r'\s*<extension>.*?</extension>', lambda m: '' if develocity(m.group(0)) else m.group(0), text, flags=re.S)):
        print(f'== Develocity extension removed from {extensions}')
        removed = True
if removed:
    for pom in root.rglob('pom.xml'):
        if not {'src', 'target'} & set(pom.relative_to(root).parts) and pom.is_file():
            rewrite(pom, lambda text: re.sub(r'\s*<predictiveSelection>.*?</predictiveSelection>', '', text, flags=re.S))
