#!/usr/bin/env python3
"""Makes a Maven build compile with ECJ (plexus-compiler-eclipse) by adding the compiler plugin to the root pom.

usage: enable-ecj-maven.py <pom.xml> <ecj version, merapi, or javac>
       enable-ecj-maven.py <effective pom> ecj-modules: prints the artifactId of every project that compiles with ECJ
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

POM, ECJ_VERSION = sys.argv[1], sys.argv[2]
PLEXUS_ECLIPSE = "2.15.0"
COMPILER_PLUGIN = "3.13.0"
MERAPI_COMPILER_PLUGIN = "3.16.0"
MERAPI_MINIMUM_COMPILER_PLUGIN = (3, 11, 0)
SHOW_WARNINGS_BY_DEFAULT = (3, 11, 0)
MERAPI = ECJ_VERSION == 'merapi'
JAVAC = ECJ_VERSION == 'javac'
CHANGED = False
ECJ_VALUE_OPTIONS = ('-properties', '-annotationpath', '-log', '-repeat', '-maxProblems')
ECJ_FLAGS = ('-enableJavadoc', '-preserveAllLocals', '-noExit', '-time', '-progress', '-referenceInfo', '-inlineJSR',
             '-genericsignature', '-Xemacs', '-failOnWarning', '--failOnWarning', '-missingNullDefault', '-noImportError', '-showversion')
ECJ_FLAG_PREFIXES = ('-warn:', '-err:', '-info:', '-nowarn:', '-proceedOnError', '-?:warn')
ECJ_KEYS = {option[1:] for option in ECJ_VALUE_OPTIONS + ECJ_FLAGS} | {'warn', 'err', 'info', 'proceedOnError'}
ECJ_COMPILERS = ('eclipse', 'jdt')
ECJ_DEPENDENCIES = ('ecj', 'tycho-compiler-jdt', 'plexus-compiler-eclipse', 'plexus-compiler-api')

def namespaced(element):
    namespace = element.tag[1:].partition('}')[0] if element.tag.startswith('{') else ''
    return lambda tag: f'{{{namespace}}}{tag}' if namespace else tag

def effective_ecj(candidate):
    eq = namespaced(candidate)
    default = (candidate.findtext(f"{eq('properties')}/{eq('maven.compiler.compilerId')}") or '').strip()
    ecj, executions, in_build = default in ECJ_COMPILERS, [], False
    for plugin in candidate.findall(f"{eq('build')}/{eq('plugins')}/{eq('plugin')}"):
        if plugin.findtext(eq('artifactId')) != 'maven-compiler-plugin':
            continue
        in_build = True
        compiler = (plugin.findtext(f"{eq('configuration')}/{eq('compilerId')}") or '').strip() or default
        ecj = compiler in ECJ_COMPILERS
        for execution in plugin.findall(f"{eq('executions')}/{eq('execution')}"):
            if ((execution.findtext(f"{eq('configuration')}/{eq('compilerId')}") or '').strip() or compiler) in ECJ_COMPILERS:
                ecj = True
                executions.append((execution.findtext(eq('id')) or '').strip())
    return ecj and in_build, executions if in_build else [], in_build

if ECJ_VERSION == 'ecj-modules':
    try:
        effective_root = ET.parse(POM).getroot()
    except (OSError, ET.ParseError) as error:
        sys.exit(f'{POM}: {error}')
    for candidate in effective_root.iter():
        if isinstance(candidate.tag, str) and candidate.tag.rpartition('}')[2] == 'project' and effective_ecj(candidate)[0]:
            artifact = (candidate.findtext(namespaced(candidate)('artifactId')) or '').strip()
            if artifact:
                print(artifact)
    sys.exit(0)
if ECJ_VERSION == 'compiler-supports-proc':
    try:
        effective_root = ET.parse(POM).getroot()
    except (OSError, ET.ParseError):
        sys.exit(1)
    candidates = [candidate for candidate in effective_root.iter()
                  if isinstance(candidate.tag, str) and candidate.tag.rpartition('}')[2] == 'project']
    versions = []
    for candidate in candidates:
        eq = namespaced(candidate)
        properties = {}
        props = candidate.find(eq('properties'))
        if props is not None:
            for prop in props:
                if isinstance(prop.tag, str):
                    properties[prop.tag.rpartition('}')[2]] = (prop.text or '').strip()
        def property_value(value):
            for _ in range(5):
                match = re.fullmatch(r'\$\{([^}]+)\}', value)
                if not match or match.group(1) not in properties:
                    break
                value = properties[match.group(1)]
            return value
        version = None
        for path in ('plugins', 'pluginManagement/plugins'):
            container = candidate.find('/'.join(eq(tag) for tag in ['build'] + path.split('/')))
            if container is None:
                continue
            for plugin in container.findall(eq('plugin')):
                if (plugin.findtext(eq('artifactId')) or '').strip() != 'maven-compiler-plugin':
                    continue
                value = property_value((plugin.findtext(eq('version')) or '').strip())
                match = re.match(r'(\d+)(?:\.(\d+))?(?:\.(\d+))?', value)
                if match:
                    version = tuple(int(part or 0) for part in match.groups())
                    break
            if version is not None:
                break
        if version is None:
            sys.exit(1)
        versions.append(version)
    sys.exit(0 if versions and all(version >= (3, 13, 0) for version in versions) else 1)
MERAPI_JAVAC = os.environ.get('MERAPI_JAVAC', '')
if MERAPI and not MERAPI_JAVAC:
    sys.exit('MERAPI_JAVAC must give the javac executable of Merapi')
MERAPI_FORK = os.environ.get('MERAPI_MODE') == 'fork'
MERAPI_MAVEN_VERSION = os.environ.get('MERAPI_MAVEN_VERSION', '')
if MERAPI and not MERAPI_FORK and not MERAPI_MAVEN_VERSION:
    sys.exit('MERAPI_MAVEN_VERSION must give the version of io.github.roisoleil:merapi-maven in the local repository')

# keep the comments: some builds read them (Camel's camel-package-maven-plugin looks for "<!-- camel ...: START -->"
# markers in parent/pom.xml and fails with a NullPointerException without them)
with open(POM, 'rb') as source:
    original = source.read()
xml_parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
xml_parser.feed(original)
tree = ET.ElementTree(xml_parser.close())
project = tree.getroot()
if project.tag.rpartition('}')[2] != 'project':
    sys.exit(0)
ns = project.tag[1:].partition('}')[0] if project.tag.startswith('{') else ''  # a pom may have no namespace
if ns:
    ET.register_namespace('', ns)
ET.register_namespace('xsi', 'http://www.w3.org/2001/XMLSchema-instance')
NESTED_NAMESPACES = {}
for prefix, uri in re.findall(rb'xmlns:([A-Za-z_][\w.-]*)\s*=\s*["\']([^"\']+)["\']', original):
    prefix, uri = prefix.decode(), uri.decode()
    if prefix != 'xsi' and not re.fullmatch(r'ns\d+', prefix) and uri not in (ns, 'http://www.w3.org/2001/XMLSchema-instance'):
        ET.register_namespace(prefix, uri)
        NESTED_NAMESPACES[prefix] = uri
q = lambda tag: f'{{{ns}}}{tag}' if ns else tag

def child(parent, tag):
    found = parent.find(q(tag))
    if found is None:
        found = ET.SubElement(parent, q(tag))
    return found

def text(parent, tag, value):
    ET.SubElement(parent, q(tag)).text = value

had_build = project.find(q('build')) is not None
build = child(project, 'build')

def ecj_compiler_args():
    """The projects.json field ecj_compiler_args: a JSON list of strings, or nothing."""
    value = os.environ.get('ECJ_COMPILER_ARGS')
    if not value:
        return []
    try:
        args = json.loads(value)
    except ValueError:
        args = None
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        sys.exit(f'ecj_compiler_args must be a list of strings: {value}')
    return args

ECJ_ARGS = ecj_compiler_args()
LOMBOK = bool(os.environ.get('ECJ_LOMBOK'))
JVM_ARGS_FILE = os.environ.get('ECJ_JVM_ARGS_FILE')
PROPERTIES = {}
for properties in [project.find(q('properties'))]:
    if properties is not None:
        for prop in properties:
            if isinstance(prop.tag, str):
                PROPERTIES.setdefault(prop.tag.rpartition('}')[2], (prop.text or '').strip())

def resolve(value):
    for _ in range(5):
        match = re.fullmatch(r'\$\{([^}]+)\}', value)
        if not match or match.group(1) not in PROPERTIES:
            break
        value = PROPERTIES[match.group(1)]
    return value

def java_level(value):
    value = resolve((value or '').strip())
    match = re.match(r'(?:1\.)?(\d+)', value)
    return int(match.group(1)) if match else None

def effective_project():
    path = os.environ.get('ECJ_EFFECTIVE_POM')
    if not path or not os.path.isfile(path):
        return None
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return None
    artifact = (project.findtext(q('artifactId')) or '').strip()
    group = (project.findtext(q('groupId')) or project.findtext(f"{q('parent')}/{q('groupId')}") or '').strip()
    candidates = [e for e in root.iter() if isinstance(e.tag, str) and e.tag.rpartition('}')[2] == 'project']
    for candidate in candidates:
        eq = namespaced(candidate)
        if (candidate.findtext(eq('artifactId')) or '').strip() != artifact:
            continue
        if group and (candidate.findtext(eq('groupId')) or '').strip() != group:
            continue
        return candidate
    return None

def effective_compiler_executions():
    candidate = EFFECTIVE_PROJECT
    if candidate is not None:
        eq = namespaced(candidate)
        found = {}
        for tag in ('release', 'target', 'source'):
            EFFECTIVE_LEVELS.append(candidate.findtext(f"{eq('properties')}/{eq('maven.compiler.' + tag)}"))
        EFFECTIVE_PROC.append(candidate.findtext(f"{eq('properties')}/{eq('maven.compiler.proc')}") or '')
        for plugin in candidate.findall(f"{eq('build')}/{eq('plugins')}/{eq('plugin')}"):
            if plugin.findtext(eq('artifactId')) != 'maven-compiler-plugin':
                continue
            for tag in ('release', 'target', 'source'):
                EFFECTIVE_LEVELS.append(plugin.findtext(f"{eq('configuration')}/{eq(tag)}"))
            for execution in plugin.findall(f"{eq('executions')}/{eq('execution')}"):
                args = execution.find(f"{eq('configuration')}/{eq('compilerArgs')}")
                if args is not None:
                    values = [(arg.text or '').strip() for arg in args if isinstance(arg.tag, str)]
                    proc = (execution.findtext(f"{eq('configuration')}/{eq('proc')}") or '').strip()
                    if proc in ('none', 'only') and f'-proc:{proc}' not in values:
                        values.append(f'-proc:{proc}')
                    found[(execution.findtext(eq('id')) or '').strip()] = values
        return found
    return {}

EFFECTIVE_LEVELS = []
EFFECTIVE_PROC = []
EFFECTIVE_PROJECT = effective_project()
EFFECTIVE_EXECUTIONS = effective_compiler_executions()
EFFECTIVE_ECJ, EFFECTIVE_ECJ_EXECUTIONS, EFFECTIVE_COMPILER_IN_BUILD = (
    effective_ecj(EFFECTIVE_PROJECT) if EFFECTIVE_PROJECT is not None else (False, [], False))
ECJ_NATIVE_BUILD = bool(os.environ.get('ECJ_NATIVE_BUILD'))

def is_parent_pom():
    packaging = (project.findtext(q('packaging')) or 'jar').strip()
    return packaging == 'pom' or project.find(q('modules')) is not None

def add_effective_proc_none():
    if is_parent_pom() or EFFECTIVE_PROJECT is None or effective_property('maven.compiler.proc'):
        return
    eq = namespaced(EFFECTIVE_PROJECT)
    effective = next((p for p in EFFECTIVE_PROJECT.findall(f"{eq('build')}/{eq('plugins')}/{eq('plugin')}")
                      if p.findtext(eq('artifactId')) == 'maven-compiler-plugin'), None)
    if effective is None or effective.find(f"{eq('configuration')}/{eq('annotationProcessorPaths')}") is None:
        return
    if any(config.find(eq('proc')) is not None for config in effective.iter(eq('configuration'))):
        return
    for paths in effective.iter(eq('annotationProcessorPaths')):
        artifacts = [(entry.findtext(eq('artifactId')) or '').strip() for entry in paths if isinstance(entry.tag, str)]
        if not artifacts or any(artifact != 'error_prone_core' for artifact in artifacts):
            return
    plugins = build.find(q('plugins'))
    if plugins is None or not compiler_plugins(plugins):
        return
    plugin = compiler_plugins(plugins)[0]
    if any(config.find(q('proc')) is not None for config in plugin.iter(q('configuration'))):
        return
    text(child(plugin, 'configuration'), 'proc', 'none')
    print(f'{POM}: proc none, the inherited Error Prone processor path was dropped')

def effective_property(name):
    if EFFECTIVE_PROJECT is None:
        return None
    eq = namespaced(EFFECTIVE_PROJECT)
    value = EFFECTIVE_PROJECT.findtext(f"{eq('properties')}/{eq(name)}")
    return value.strip() if value is not None else None

def resolve_compiler(value):
    value = resolve(value)
    match = re.fullmatch(r'\$\{([^}]+)\}', value)
    return (effective_property(match.group(1)) or value) if match else value

ECJ_PROPERTY = (any(resolve_compiler((compiler.text or '').strip()) in ECJ_COMPILERS for compiler in project.iter(q('maven.compiler.compilerId')))
                or effective_property('maven.compiler.compilerId') in ECJ_COMPILERS)
# the compiler plugins of the pluginManagement sections: the ECJ arguments go to the plugins of the builds only
MANAGED = {plugin for management in project.iter(q('pluginManagement')) for plugin in management.iter(q('plugin'))}
IN_PROFILES = {plugin for profile in project.iter(q('profile')) for plugin in profile.iter(q('plugin'))}

def add_ecj(plugin):
    """Adds the ECJ dependencies and compilerId to a compiler plugin, keeping its other configuration."""
    remove_dependencies(plugin, lambda artifact: artifact in ('ecj', 'tycho-compiler-jdt') or artifact.startswith('plexus-compiler-'))
    dependencies = child(plugin, 'dependencies')
    added = [('org.codehaus.plexus', 'plexus-compiler-eclipse', PLEXUS_ECLIPSE)]
    if not LOMBOK:
        added.append(('org.eclipse.jdt', 'ecj', ECJ_VERSION))
    for group, artifact, version in added:
        dependency = ET.SubElement(dependencies, q('dependency'))
        text(dependency, 'groupId', group)
        text(dependency, 'artifactId', artifact)
        text(dependency, 'version', version)
        if LOMBOK and artifact == 'plexus-compiler-eclipse':
            exclusion = ET.SubElement(child(dependency, 'exclusions'), q('exclusion'))
            text(exclusion, 'groupId', 'org.eclipse.jdt')
            text(exclusion, 'artifactId', 'ecj')
    configuration = child(plugin, 'configuration')
    for old in configuration.findall(q('compilerId')):
        configuration.remove(old)
    text(configuration, 'compilerId', 'eclipse')
    forked_processor_options(plugin, configuration)
    if os.environ.get('ECJ_NO_MODULE_PATH'):
        # ECJ's javax.tools compiler ignores --patch-module (EclipseCompilerImpl.setPaths does not call handlePatchModule),
        # so the tests are not patched into the module of the main code
        for old in configuration.findall(q('useModulePath')):
            configuration.remove(old)
        text(configuration, 'useModulePath', 'false')
        # test sources with their own module-info.java (Logback) are modules of their own: compile them as plain classes
        for old in configuration.findall(q('testExcludes')):
            configuration.remove(old)
        text(ET.SubElement(configuration, q('testExcludes')), 'testExclude', '**/module-info.java')
        # the main module-info.java too: its dependencies are on the class path, so the module cannot read them
        for old in configuration.findall(q('excludes')):
            configuration.remove(old)
        text(ET.SubElement(configuration, q('excludes')), 'exclude', '**/module-info.java')
    if os.environ.get('ECJ_OVERRIDE_COMPILER_ARGS'):
        # javac only arguments that a remote parent pom sets in the executions (Log4j: ErrorProne options): replace them
        executions = child(plugin, 'executions')
        for execution_id in ('default-compile', 'default-testCompile'):
            execution = next((e for e in executions.findall(q('execution')) if e.findtext(q('id')) == execution_id), None)
            if execution is None:
                execution = ET.SubElement(executions, q('execution'))
                text(execution, 'id', execution_id)
            execution_configuration = child(execution, 'configuration')
            for old in execution_configuration.findall(q('compilerArgs')):
                execution_configuration.remove(old)
            ET.SubElement(execution_configuration, q('compilerArgs'), {'combine.self': 'override'})
    # a recent compiler plugin: old ones fail with plexus-compiler-eclipse (API incompatibility, or version 4.0.0-beta resolved)
    recent_compiler_plugin(plugin)
    level = max(filter(None, [java_level(configuration.findtext(q(tag))) for tag in ('release', 'target', 'source')]
                       + [java_level(PROPERTIES.get(f'maven.compiler.{tag}')) for tag in ('release', 'target', 'source')]
                       + [java_level(value) for value in EFFECTIVE_LEVELS]),
                default=None)
    configurations = [configuration] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}")
    for config in configurations:
        for fail in config.findall(q('failOnWarning')):
            config.remove(fail)
        text(config, 'failOnWarning', 'false')
    if plugin not in MANAGED and plugin not in IN_PROFILES:
        override_effective_args(plugin, level)
    for args in plugin.iter(q('compilerArgs')):
        clean_compiler_args(args, level)
    for config in configurations:
        if config.find(q('includes')) is not None:
            execution = next((e for e in plugin.findall(f"{q('executions')}/{q('execution')}")
                              if e.find(q('configuration')) is config), None)
            goals = ' '.join(g.text or '' for g in execution.iter(q('goal'))) if execution is not None else ''
            execution_id = execution.findtext(q('id')) if execution is not None else ''
            test = 'testCompile' in goals or 'testCompile' in (execution_id or '')
            if execution is None:
                executions = child(plugin, 'executions')
                execution = next((e for e in executions.findall(q('execution'))
                                  if (e.findtext(q('id')) or '').strip() == 'default-compile'), None)
                if execution is None:
                    execution = ET.SubElement(executions, q('execution'))
                    text(execution, 'id', 'default-compile')
                config = child(execution, 'configuration')
            args = config.find(q('compilerArgs'))
            if args is None:
                args = ET.SubElement(config, q('compilerArgs'), {'combine.children': 'append'})
            if '-sourcepath' not in [(arg.text or '').strip() for arg in args if isinstance(arg.tag, str)]:
                text(args, 'arg', '-sourcepath')
                text(args, 'arg', '${project.build.testSourceDirectory}' if test else '${project.build.sourceDirectory}')
    add_proc_args(plugin, configuration)
    if ECJ_ARGS and plugin not in MANAGED:
        add_ecj_args(plugin, configuration)

def version_tuple(value):
    return tuple(int(x) for x in re.findall(r'\d+', value)[:3] + [0, 0, 0])[:3]

def effective_compiler_version():
    if EFFECTIVE_PROJECT is None:
        return None
    eq = namespaced(EFFECTIVE_PROJECT)
    for path in ('plugins', 'pluginManagement/plugins'):
        for plugin in EFFECTIVE_PROJECT.findall('/'.join(eq(tag) for tag in ['build'] + path.split('/') + ['plugin'])):
            value = (plugin.findtext(eq('version')) or '').strip()
            if (plugin.findtext(eq('artifactId')) or '').strip() == 'maven-compiler-plugin' and re.match(r'\d', value):
                return version_tuple(value)
    return None

def recent_compiler_plugin(plugin, recent=COMPILER_PLUGIN, resolved=False, minimum=(3, 13, 0)):
    version = plugin.find(q('version'))
    value = (resolve((version.text or '').strip()) if resolved else version.text) if version is not None else None
    if version is not None and not value:
        return None
    if value is None or value.startswith('${'):
        old = effective_compiler_version() if resolved else None
        if old is not None and old >= minimum:
            return None
        if version is None:
            text(plugin, 'version', recent)
        else:
            version.text = recent
        return old
    old = version_tuple(value)
    if old < minimum:
        version.text = recent
        return old
    return None

def keep_hidden_warnings(plugin, old):
    configurations = [child(plugin, 'configuration')] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}")
    if old is None or old >= SHOW_WARNINGS_BY_DEFAULT or 'maven.compiler.showWarnings' in PROPERTIES:
        return
    if any(config.find(q('showWarnings')) is not None for config in configurations):
        return
    text(configurations[0], 'showWarnings', 'false')
    print(f'{POM}: showWarnings false, the default of maven-compiler-plugin {".".join(map(str, old))} (-nowarn)')

def remove_dependencies(plugin, removed):
    dependencies = plugin.find(q('dependencies'))
    for dependency in list(dependencies.findall(q('dependency'))) if dependencies is not None else []:
        if removed((dependency.findtext(q('artifactId')) or '').strip()):
            dependencies.remove(dependency)

def ecj_native(plugin):
    compilers = [resolve_compiler((compiler.text or '').strip()) for compiler in plugin.iter(q('compilerId'))]
    return any(compiler in ECJ_COMPILERS for compiler in compilers) or (not compilers and ECJ_PROPERTY)

def ecj_only(value):
    return value in ECJ_FLAGS or value.startswith(ECJ_FLAG_PREFIXES) or bool(re.fullmatch(r'-(1\.[3-8]|[5-9]|[1-9]\d)', value))

def without_ecj_tokens(tokens, drop_value=False):
    kept = []
    for token in tokens:
        value = resolve(token)
        if drop_value or value in ECJ_VALUE_OPTIONS or ecj_only(value):
            drop_value = not drop_value and value in ECJ_VALUE_OPTIONS
            print(f'{POM}: ECJ argument dropped: {value}')
        else:
            kept.append(token)
    return kept, drop_value

def text_only(args):
    return not any(isinstance(arg.tag, str) for arg in args) and bool((args.text or '').strip())

def drop_ecj_args(plugin):
    dropped = False
    for arguments in plugin.iter(q('compilerArguments')):
        for entry in list(arguments):
            if isinstance(entry.tag, str) and entry.tag.rpartition('}')[2] in ECJ_KEYS:
                arguments.remove(entry)
                dropped = True
                print(f'{POM}: ECJ argument dropped: -{entry.tag.rpartition("}")[2]} {(entry.text or "").strip()}')
    for args in plugin.iter(q('compilerArgs')):
        if text_only(args):
            continue
        drop_value = False
        for arg in list(args):
            if not isinstance(arg.tag, str):
                continue
            tokens = (arg.text or '').split()
            kept, drop_value = without_ecj_tokens(tokens, drop_value)
            if len(kept) != len(tokens):
                dropped = True
                if kept:
                    arg.text = ' '.join(kept)
                else:
                    args.remove(arg)
        if not any(isinstance(arg.tag, str) for arg in args):
            for arg in list(args):
                args.remove(arg)
            args.text = None
    for parent in list(plugin.iter()):
        for argument in parent.findall(q('compilerArgument')):
            tokens = (argument.text or '').split()
            kept, _ = without_ecj_tokens(tokens)
            if len(kept) != len(tokens):
                dropped = True
                if kept:
                    argument.text = ' '.join(kept)
                else:
                    parent.remove(argument)
    return dropped

def no_ecj_warnings(plugin):
    configuration = child(plugin, 'configuration')
    for config in [configuration] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}"):
        for fail in config.findall(q('failOnWarning')):
            config.remove(fail)
    text(configuration, 'failOnWarning', 'false')

def javac_executions(plugin):
    for execution_id in EFFECTIVE_ECJ_EXECUTIONS:
        executions = child(plugin, 'executions')
        execution = next((e for e in executions.findall(q('execution')) if (e.findtext(q('id')) or '').strip() == execution_id), None)
        if execution is None:
            execution = ET.SubElement(executions, q('execution'))
            text(execution, 'id', execution_id)
        configuration = child(execution, 'configuration')
        for tag, value in (('compilerId', 'javac'), ('failOnWarning', 'false')):
            for old in configuration.findall(q(tag)):
                configuration.remove(old)
            text(configuration, tag, value)

def drop_error_prone(plugin):
    dropped = False
    for args in plugin.iter(q('compilerArgs')):
        for arg in list(args):
            if isinstance(arg.tag, str) and resolve((arg.text or '').strip()).startswith(('-Xplugin:ErrorProne', '-XDcompilePolicy')):
                args.remove(arg)
                dropped = True
                print(f'{POM}: Error Prone argument dropped: {(arg.text or "").strip()}')
    for config in plugin.iter(q('configuration')):
        for tag in ('compilerArgument', 'testCompilerArgument'):
            for arg in list(config.findall(q(tag))):
                if resolve((arg.text or '').strip()).startswith(('-Xplugin:ErrorProne', '-XDcompilePolicy')):
                    config.remove(arg)
                    dropped = True
                    print(f'{POM}: Error Prone argument dropped: {(arg.text or "").strip()}')
        for paths in list(config.findall(q('annotationProcessorPaths'))):
            had_error_prone = False
            for path in list(paths):
                if isinstance(path.tag, str) and (path.findtext(q('artifactId')) or '').strip() == 'error_prone_core':
                    paths.remove(path)
                    had_error_prone = True
                    dropped = True
                    print(f'{POM}: Error Prone processor path dropped')
            remaining = [path for path in paths if isinstance(path.tag, str)]
            if had_error_prone and not remaining and config.find(q('proc')) is None \
                    and 'maven.compiler.proc' not in PROPERTIES:
                config.remove(paths)
                if not is_parent_pom():
                    text(config, 'proc', 'none')
                    print(f'{POM}: proc none, the Error Prone processor path was dropped')
    return dropped

def add_javac(plugin):
    global CHANGED
    if ecj_native(plugin) or EFFECTIVE_ECJ:
        CHANGED = True
        drop_error_prone(plugin)
        remove_dependencies(plugin, ECJ_DEPENDENCIES.__contains__)
        for compiler in plugin.iter(q('compilerId')):
            if resolve_compiler((compiler.text or '').strip()) in ECJ_COMPILERS:
                compiler.text = 'javac'
        no_ecj_warnings(plugin)
        print(f'{POM}: compiler plugin of ECJ changed to javac')
    elif ECJ_NATIVE_BUILD:
        CHANGED = True
        drop_error_prone(plugin)
        no_ecj_warnings(plugin)
        print(f'{POM}: failOnWarning off: a pom of the build compiles with ECJ and the effective pom failed')
    if drop_ecj_args(plugin):
        CHANGED = True

def add_merapi(plugin):
    drop_error_prone(plugin)
    if ecj_native(plugin):
        no_ecj_warnings(plugin)
        remove_dependencies(plugin, ECJ_DEPENDENCIES.__contains__)
    drop_ecj_args(plugin)
    configuration = child(plugin, 'configuration')
    if MERAPI_FORK:
        settings = (('compilerId', 'javac'), ('fork', 'true'), ('executable', MERAPI_JAVAC))
    else:
        remove_dependencies(plugin, lambda artifact: artifact in ('ecj', 'tycho-compiler-jdt', 'merapi-maven') or artifact.startswith('plexus-compiler-'))
        dependencies = child(plugin, 'dependencies')
        dependency = ET.SubElement(dependencies, q('dependency'))
        text(dependency, 'groupId', 'io.github.roisoleil')
        text(dependency, 'artifactId', 'merapi-maven')
        text(dependency, 'version', MERAPI_MAVEN_VERSION)
        keep_hidden_warnings(plugin, recent_compiler_plugin(plugin, MERAPI_COMPILER_PLUGIN, resolved=True,
                                                            minimum=MERAPI_MINIMUM_COMPILER_PLUGIN))
        settings = (('compilerId', 'merapi'), ('fork', 'false'), ('executable', MERAPI_JAVAC),
                    ('forceJavacCompilerUse', 'false'), ('forceLegacyJavacApi', 'false'))
    if not MERAPI_FORK:
        for args in plugin.iter(q('compilerArgs')):
            move_jvm_args(args)
        forked_processor_options(plugin, configuration)
    for config in [configuration] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}"):
        if config is not configuration and not any(config.find(q(tag)) is not None for tag, _ in settings):
            continue
        for tag, value in settings:
            for old in config.findall(q(tag)):
                config.remove(old)
            text(config, tag, value)

def override_effective_args(plugin, level):
    for execution_id, values in EFFECTIVE_EXECUTIONS.items():
        if os.environ.get('ECJ_OVERRIDE_COMPILER_ARGS') and execution_id in ('default-compile', 'default-testCompile'):
            continue
        effective = ET.Element(q('compilerArgs'))
        for value in values:
            text(effective, 'arg', value)
        clean_compiler_args(effective, level)
        cleaned = [(arg.text or '').strip() for arg in effective if isinstance(arg.tag, str)]
        if cleaned == values:
            continue
        executions = child(plugin, 'executions')
        execution = next((e for e in executions.findall(q('execution')) if (e.findtext(q('id')) or '').strip() == execution_id), None)
        if execution is None:
            execution = ET.SubElement(executions, q('execution'))
            text(execution, 'id', execution_id)
        execution_configuration = child(execution, 'configuration')
        for old in execution_configuration.findall(q('compilerArgs')):
            execution_configuration.remove(old)
        args = ET.SubElement(execution_configuration, q('compilerArgs'), {'combine.self': 'override'})
        for value in cleaned:
            text(args, 'arg', value)

def move_jvm_args(args):
    if text_only(args):
        return
    jvm_option = None
    for arg in list(args):
        if not isinstance(arg.tag, str):
            continue
        value = resolve((arg.text or '').strip())
        if jvm_option is not None and value.startswith('-J'):
            if JVM_ARGS_FILE and '${' not in value:
                with open(JVM_ARGS_FILE, 'a') as jvm_args:
                    jvm_args.write(f'{jvm_option}={value[2:]}\n')
            else:
                print(f'{POM}: JVM option of the compiler arguments dropped: {jvm_option} {value[2:]}')
            jvm_option = None
            args.remove(arg)
            continue
        jvm_option = None
        if value.startswith('-J'):
            if value[2:] in ('--add-opens', '--add-exports', '--add-modules', '--add-reads'):
                jvm_option = value[2:]
            elif JVM_ARGS_FILE and '${' not in value and value[2:].startswith(('--add-opens=', '--add-exports=', '--add-modules=', '--add-reads=')):
                with open(JVM_ARGS_FILE, 'a') as jvm_args:
                    jvm_args.write(value[2:] + '\n')
            else:
                print(f'{POM}: JVM option of the compiler arguments dropped: {value[2:]}')
            args.remove(arg)
    if not any(isinstance(arg.tag, str) for arg in args):
        for arg in list(args):
            args.remove(arg)
        args.text = None

def forked_processor_options(plugin, configuration):
    configuration_fork = configuration.findtext(q('fork')) or PROPERTIES.get('maven.compiler.fork', '')
    for config in [configuration] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}"):
        fork = config.findtext(q('fork')) or configuration_fork
        args = config.find(q('compilerArgs'))
        if args is not None and resolve(fork.strip()) == 'true':
            basedir_processor_options(args)

def basedir_processor_options(args):
    for arg in args:
        if not isinstance(arg.tag, str):
            continue
        match = re.fullmatch(r'(-A[^=]+=)(.+)', (arg.text or '').strip())
        if not match or '${' in match.group(2) or os.path.isabs(match.group(2)) or not re.search(r'[/\\.]', match.group(2)):
            continue
        if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(POM)), match.group(2))):
            arg.text = match.group(1) + '${project.basedir}/' + match.group(2)
            print(f'{POM}: processor option relative to the module directory of the forked compiler: {arg.text}')

def clean_compiler_args(args, level=None):
    """Adapts a compilerArgs list to the ECJ batch compiler, which rejects the javac only options."""
    if text_only(args):
        return
    drop_value = False
    jvm_option = None
    for arg in list(args):
        if not isinstance(arg.tag, str):  # a comment
            continue
        value = resolve((arg.text or '').strip())
        if jvm_option is not None and value.startswith('-J'):
            if JVM_ARGS_FILE and '${' not in value:
                with open(JVM_ARGS_FILE, 'a') as jvm_args:
                    jvm_args.write(f'{jvm_option}={value[2:]}\n')
            jvm_option = None
            args.remove(arg)
            continue
        jvm_option = None
        if drop_value:
            drop_value = False
            args.remove(arg)
        elif value in ('-h', '-Xmaxerrs', '-Xmaxwarns', '--add-opens') or (value == '-extdirs' and level is not None and level >= 9):
            drop_value = True
            args.remove(arg)
        elif value.startswith('--add-opens='):
            args.remove(arg)
        elif value.startswith('-J'):
            if value[2:] in ('--add-opens', '--add-exports', '--add-modules', '--add-reads'):
                jvm_option = value[2:]
            elif JVM_ARGS_FILE and '${' not in value and value[2:].startswith(('--add-opens=', '--add-exports=', '--add-modules=', '--add-reads=')):
                with open(JVM_ARGS_FILE, 'a') as jvm_args:
                    jvm_args.write(value[2:] + '\n')
            args.remove(arg)
        elif not value or value.startswith(('--should-stop', '-Xplugin', '-XD', '-Werror', '-Xlint', '-Xdoclint')):
            # an element without a value (Jersey: <XDignore.symbol.file />) reaches plexus-compiler-eclipse as a null argument
            args.remove(arg)
        elif value.startswith(('--add-exports=', '--add-reads=', '--add-modules=', '--module-version=', '--release=',
                               '--limit-modules=', '--module-path=', '--class-path=', '--source-path=', '--patch-module=')):
            option, _, module = value.partition('=')
            arg.text = option
            following = ET.Element(arg.tag)
            following.text = module
            following.tail = arg.tail
            args.insert(list(args).index(arg) + 1, following)
    # what stays of an emptied list (a comment, white space) reaches plexus-compiler-eclipse as a null argument (Jersey)
    if not any(isinstance(arg.tag, str) for arg in args):
        for arg in list(args):
            args.remove(arg)
        args.text = None

def add_proc_args(plugin, configuration):
    """Passes <proc>none</proc> (or only) as an argument too: plexus-compiler-eclipse up to 2.18.0 drops it unless
    processors or a processor path are configured as well, and ECJ then runs the processors that it finds on the class
    path (Hibernate Validator's annotation-processor module: its own processor, listed in META-INF/services before it
    is compiled, "Provider ... not found"). Fixed in plexus-compiler 9d3498e519, not released yet."""
    configurations = [configuration] + plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}")
    plugin_proc = resolve((configuration.findtext(q('proc')) or PROPERTIES.get('maven.compiler.proc', '')
                           or next((value for value in EFFECTIVE_PROC if value), '')).strip())
    for config in configurations:
        proc = resolve((config.findtext(q('proc')) or '').strip())
        if not proc and (config is configuration or config.find(q('compilerArgs')) is not None):
            proc = plugin_proc
        if proc not in ('none', 'only'):
            continue
        args = config.find(q('compilerArgs'))
        if args is None:
            args = ET.SubElement(config, q('compilerArgs'), {'combine.children': 'append'})
        if f'-proc:{proc}' not in [(arg.text or '').strip() for arg in args if isinstance(arg.tag, str)]:
            text(args, 'arg', f'-proc:{proc}')

def add_ecj_args(plugin, configuration):
    """Adds the projects.json ecj_compiler_args (WildFly: where the JBoss Logging processor looks for the translation
    files; without it the processor asks Filer.getResource for a file that does not exist, which javac allows).

    They are appended (Maven merges the <arg> lists of a pom and its parents by position), so every pom of a hierarchy
    adds them once more: an argument must allow repetition. An execution with its own compilerArgs, the override of
    override_compiler_args included, does not see the plugin level ones: it gets them too. The executions that a remote
    parent defines with compilerArgs are not covered. compile and testCompile get the same arguments."""
    lists = [configuration.find(q('compilerArgs'))]
    if lists[0] is None:
        lists = [ET.SubElement(configuration, q('compilerArgs'), {'combine.children': 'append'})]
    lists += plugin.findall(f"{q('executions')}/{q('execution')}/{q('configuration')}/{q('compilerArgs')}")
    for args in lists:
        for value in ECJ_ARGS:
            text(args, 'arg', value)

def compiler_plugins(plugins):
    return [p for p in plugins.findall(q('plugin')) if p.findtext(q('artifactId')) == 'maven-compiler-plugin']

def new_compiler(plugins):
    plugin = ET.Element(q('plugin'))
    plugins.insert(0, plugin)
    text(plugin, 'groupId', 'org.apache.maven.plugins')
    text(plugin, 'artifactId', 'maven-compiler-plugin')
    return plugin

# every maven-compiler-plugin of the pom: build, pluginManagement and profiles
declared = [p for p in project.iter(q('plugin')) if p.findtext(q('artifactId')) == 'maven-compiler-plugin']
ERROR_PRONE_DROP = MERAPI or (JAVAC and (ECJ_NATIVE_BUILD or EFFECTIVE_ECJ or any(ecj_native(plugin) for plugin in declared)))
enable = add_javac if JAVAC else add_merapi if MERAPI else add_ecj
for plugin in declared:
    enable(plugin)
    if JAVAC:
        continue
    # an execution (or a profile) that sets its own compiler would win over the plugin level setting
    for compiler in plugin.iter(q('compilerId')):
        compiler.text = ('javac' if MERAPI_FORK else 'merapi') if MERAPI else 'eclipse'
# A pom packaging (a parent or an aggregator) compiles nothing: a compiler plugin in its build would run the compiler
# executions it inherits (PMD's pmd-scala-common, whose sources the pmd-scala_2.1x modules compile), so the plugin goes
# to its pluginManagement, which its children inherit (and every pom of the build is rewritten anyway).
if JAVAC:
    for compiler in project.iter(q('maven.compiler.compilerId')):
        if resolve_compiler((compiler.text or '').strip()) in ECJ_COMPILERS:
            compiler.text = 'javac'
            CHANGED = True
    if EFFECTIVE_ECJ and EFFECTIVE_COMPILER_IN_BUILD:
        plugins = child(build, 'plugins')
        plugin = (compiler_plugins(plugins) or [new_compiler(plugins)])[0]
        configuration = child(plugin, 'configuration')
        for old in configuration.findall(q('compilerId')):
            configuration.remove(old)
        text(configuration, 'compilerId', 'javac')
        no_ecj_warnings(plugin)
        javac_executions(plugin)
        CHANGED = True
        print(f'{POM}: the effective pom compiles with ECJ: compiler plugin of the build set to javac')
    if not CHANGED:
        sys.exit(0)
    if not had_build and len(build) == 0:
        project.remove(build)
elif (project.findtext(q('packaging')) or '').strip() == 'pom':
    if all(plugin in IN_PROFILES for plugin in declared):
        plugin = new_compiler(child(child(build, 'pluginManagement'), 'plugins'))
        MANAGED.add(plugin)  # not a plugin of the build: no ECJ arguments
        enable(plugin)
else:
    plugins = child(build, 'plugins')
    if not compiler_plugins(plugins):
        enable(new_compiler(plugins))
if ERROR_PRONE_DROP:
    add_effective_proc_none()
# ElementTree drops what comes before and after the root element (the license header that apache-rat and the copyright
# plugins check, the XML declaration that sortpom compares) and writes its own declaration: keep the original ones.
# The prolog: a byte order mark, the declaration, comments, processing instructions and a DOCTYPE (with its internal
# subset); the epilogue: everything after the last end tag of the root element.
def original_text():
    declared = re.match(rb'(?:\xef\xbb\xbf)?\s*<\?xml[^>]*encoding=["\']([^"\']+)', original)
    encoding = declared.group(1).decode('ascii') if declared else 'UTF-8'
    try:
        return original.decode(encoding), encoding
    except (LookupError, UnicodeDecodeError):
        return None, None

text, encoding = original_text()
prolog = epilogue = None
if text is not None:
    prolog = re.match(r'\ufeff?(?:\s|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>\[]*(?:\[.*?\])?\s*>)*', text, re.S).group(0)
    ends = list(re.finditer(r'</(?:[\w.-]+:)?project\s*>', text))
    epilogue = text[ends[-1].end():] if ends else None
if prolog is not None and epilogue is not None:
    body = ET.tostring(project, encoding='unicode')
    for prefix, uri in NESTED_NAMESPACES.items():
        declaration = f'xmlns:{prefix}="{uri}"'
        body = re.sub(rf'<([\w.:-]+)((?:\s+[\w.:-]+="[^"]*")*?\s+{re.escape(prefix)}:[\w.-]+="[^"]*"[^>]*)>',
                      lambda m: m.group(0) if declaration in m.group(0) else f'<{m.group(1)} {declaration}{m.group(2)}>', body)
        body = re.sub(rf'<({re.escape(prefix)}:[\w.-]+)(?![^>]*{re.escape(declaration)})(?=[\s/>])',
                      lambda m: f'<{m.group(1)} {declaration}', body)
    with open(POM, 'wb') as target:
        target.write((prolog + body + epilogue).encode(encoding, 'xmlcharrefreplace'))
else:
    # an encoding that Python does not know, or no end tag found: the pom compiles with ECJ all the same
    tree.write(POM, encoding='UTF-8', xml_declaration=True)
print(f'{POM}: compiling with javac' if JAVAC else (f'{POM}: compiling with Merapi {MERAPI_JAVAC}' if MERAPI_FORK else f'{POM}: compiling with Merapi in the Maven JVM (merapi-maven {MERAPI_MAVEN_VERSION})') if MERAPI else f'{POM}: compiling with ECJ {ECJ_VERSION}')
