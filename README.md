# ECJ non-regression test

<!-- bmc-badge:start -->
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/heliosgillr)
<!-- bmc-badge:end -->

Compiles real open source projects with the latest `eclipse.jdt.core` compiler (ECJ, built from `master`) and with the
last released ECJ, and reports the compile errors that only the new compiler gives. It catches the regressions that
the compiler's own test suite does not: valid code in the wild that a recent change makes ECJ reject.

## What is built

| Project | How |
|---|---|
| JDK (`java.base`, `java.xml`, `java.net.http`, `java.desktop`) | batch compiler on the sources of the runner's JDK (`src.zip`) |
| Apache Commons IO, Lang, Collections, Math, Compress, Codec | Maven |
| Jackson Databind, Gson, Guava, Guice, AssertJ, Joda-Time, jsoup, Jetty, Netty, Apache Maven | Maven |
| XWiki Commons | Maven |
| 49 more Maven projects: Apache Commons (BeanUtils, CLI, CSV, Text, Net, Pool, DBCP, Validator, JEXL, Configuration, FileUpload, VFS, BCEL, Exec, Imaging, RNG, Numbers, Statistics, Geometry, Logging, Email, Digester), HttpComponents, Log4j 2, Shiro, ZooKeeper, Curator, Velocity, Jackson core and annotations, MyBatis, Hibernate Validator, JSqlParser, JavaParser, Checkstyle, PMD, JUnit 4, SLF4J, Logback, H2, Dropwizard, JDBI, REST Assured, Tika, PDFBox, ActiveMQ, Avro, Maven Surefire | Maven (see `projects.json` for the exact list and commits) |
| 122 more Maven projects: Spring Data, Spring AI, Dubbo, HBase, Hadoop, Ignite, NiFi, ShardingSphere, Jena, CXF, Jenkins, Debezium, Liquibase, Nacos, Sentinel, Apollo, Jedis, Lettuce, HikariCP, Vavr, Truth, google-java-format, JMH, Undertow, Thymeleaf, ZXing, JTS... | Maven (see `projects.json`) |
| Eclipse Collections | Maven (`install`) |
| JavaHamcrest | Gradle (ECJ Gradle plugin, see `patches/`) |
| Quarkus, Camel, WildFly | Maven (`install`, several hours: the baseline and the head ECJ run in two parallel jobs) |

Every project is pinned to a commit (`projects.json`), so the known errors stay the same from one run to the next.
Update the pins in a pull request.

## Performance: javac against ECJ

Every project is also built with the JDK's `javac` (label `javac`, no ECJ, no patch). Its poms are not quite untouched:
`enable-ecj-maven.py <pom> javac` runs on every `pom*.xml`, like the `merapi` and ECJ labels (the parents and modules
of other names too, Jasperreports's `core/pom-common.xml`: the labels are compared with each other, so they rewrite the
same poms), and gives `javac` back to the compiler plugins that compile
with ECJ themselves: a `maven-compiler-plugin` whose `compilerId`, or `maven.compiler.compilerId`, is `eclipse`, in the
pom or in its effective configuration (`help:effective-pom`, as for the ECJ labels: a `compilerId` that a parent, its
`pluginManagement` or a property gives; Jgit's `ecj` profile, active by default, Sqlancer). These plugins lose their
ECJ dependencies (`ecj`, `plexus-compiler-eclipse`, a pinned `plexus-compiler-api`), their ECJ only arguments such as
`-properties <prefs file>` and `failOnWarning`, set for the warnings of ECJ; a module that inherits ECJ gets a compiler
plugin with `javac` and `failOnWarning` false, for its executions too. When the effective pom fails, `failOnWarning`
is turned off in every compiler plugin of a build whose poms give `eclipse` (or a property) as `compilerId`. The other
poms only lose the ECJ only arguments, which `javac` would reject anyway, so that the label measures `javac`. A `javac`
build that says `Compiling with eclipse` is reported as `javac not used` (maven-compiler-plugin 3.11.0 and later only:
the older ones do not name the compiler); when the effective pom, computed again after the rewrite, still compiles
with ECJ (a remote parent), the log says so (`== the effective pom still compiles with ECJ after the rewrite`). The `merapi` label drops the same ECJ only arguments, Error Prone arguments and processor paths. On JDK 23 and later, when the poms do not choose, the `javac` and `merapi` labels pass `-Dmaven.compiler.proc=full` so the annotation processors of the class path run as with ECJ. The incremental builds of
gitflow-incremental-builder are off for every label (`-Dgib.disable=true` since its version 3.12, `-Dgib.enabled=false` before): it found no change and compiled nothing
(TestcontainersSpringBoot). A successful build that produced no class file is flagged `suspect: no classes` in the
status table, the comparison of the ECJ builds (new compile errors are still a regression; a head build that compiled
nothing while the released one compiled is a regression too), `perf-compare.py` and the dashboard, and is not counted as compiling nor compared.
The ECJ builds of the JDK project write no class file on purpose (`-d none`): `"ecj_no_class_files": true` in
`projects.json` leaves the count out of their metrics. Every build runs
once, with `-Xms4g -Xmx4g -XX:+UseG1GC`: there is no warm-up build, so the wall time includes the download of the
dependencies, unless the project keeps its `~/.m2` between the runs (`"cache_m2": true` in `projects.json`; the caches
of a repository are limited to 10 GB, so only the projects with the longest downloads ask for it). The compile time is
the time spent in the compiler plugin, up to the next goal: after the last goal of a module it also holds the
dependency resolution, and so the downloads, of the next module (see `compile_module_s` below).
A build that fails on a network error (a 502 from Maven Central, a timeout) is tried again, up to 3 times.
A build is kept only when it really compiled: a pom that keeps the build successful despite compiler errors
(`<failOnError>false</failOnError>`) is reported as a failed build, and the diagnostics of the plugins that run the
compiler for themselves (delombok, annotation processing) are not reported as compile errors.

Metrics (`scripts/metrics.py`): wall and CPU time, compile time (the time spent in the compiler plugin, from the time
stamps of the Maven log; two definitions, see below), peak memory, garbage collections (`-Xlog:gc,gc+cpu`: pauses, CPU time of the GC threads,
allocated memory) and the class files produced (the number says whether both compilers did the same work).
`python3 scripts/perf-compare.py results javac head` prints, for every project that builds with both compilers, the
figures and the fastest compiler (compile time when measured, a difference under 5 % is a tie); with `--html report.html`
it also writes a standalone report with a chart (the workflow uploads it as the `performance-report` artifact).
Compile time has two definitions, both shown by `perf-compare.py` and the dashboard:

* `compile_s`, "Compile time", closes a `compile` or `testCompile` goal at the next goal, at the Reactor Summary or at the
  end of the build. Its definition never changed, so that the runs compare with each other, and it still chooses the
  fastest compiler of a project.
* `compile_module_s`, "Compile time within the module", also closes it at the header of the next module
  (`[INFO] ----< group:artifact >----`, or `[INFO] Building ... [2/5]` before Maven 3.6). It leaves out the dependency
  resolution of the next module, about half of the `compile_s` of Merapi in a full run. It still holds the downloads of
  the compiler plugin itself. It is `null` without time stamps or compiler goal (Gradle, the JDK project), and in a
  reactor of several modules built by several threads (`-T`, often in the `.mvn/maven.config` of the project;
  `compile_threads` gives their number): the output of the modules is interleaved without the name of the thread, so the
  end of a goal is unknown (the `compile_s` of these builds means little for the same reason). The runs before this metric
  do not have it: they stay readable, without it.

`perf-compare.py` prints for both the totals, the median of javac / Merapi (or ECJ) and the number of projects at 3× or
more, also for the projects whose two builds ran on the same CPU model.

Every job records its machine in `machines/<prefix>-<group>-<label>.json` (`scripts/machine.py`; in the artifacts of the
job and in `all-results`): CPU model, cores, caches, frequency and the `lscpu` flags that choose the vectorized code of
the C library and of the JVM, memory, runner image, kernel, share of the CPU stolen by the host; no host name, address or
user. The same short benchmark (1 to 4 seconds: fixed work, checked result, on one thread and on every CPU) runs at the start of the
job, before the background deletion of the tools, and at its end. `perf-compare.py` and the dashboard show the CPU models
and list the jobs that are more than 1.25 times slower than the same CPU model, or 1.75 times slower than the run, whose speed changed
by more than 10 % during the job, or that lost more than 2 % of the CPU to the host. The figures are not corrected.
The Java Flight Recording (head run, about 1 % overhead) keeps the last measured build. Allocated memory is approximate (heap occupancy between collections). Failing builds are not compared. Shared CI runners are noisy: read the table as a trend.

## Merapi

[Merapi](https://github.com/RoiSoleil/merapi) is a Java compiler written in Rust that accepts the command line of
`javac`. The label `merapi` builds a project like `javac`, except that the compiler is Merapi: Maven builds
run it in the Maven JVM through its Maven integration (the `merapi` compilerId of `io.github.roisoleil:merapi-maven`),
as the `javac` label runs `javac` in process through `javax.tools`; Gradle builds and the JDK project fork it. It is
the real-world test of Merapi and `python3 scripts/perf-compare.py results javac merapi` compares it
with `javac`. Merapi only compiles a subset of Java yet (no generics, inner classes, lambdas or enums): most projects
fail with "... is not implemented yet" errors, so the label is off by default and only runs on a few small projects
(see [Run it](#run-it)).

* `scripts/build-merapi.sh <merapi checkout> <output> [<jar>]` builds Merapi (`cargo build --release`) and copies the
  binary to `<output>` (unless `<output>` is empty); with `<jar>`, it also builds `libmerapi_jni.so` (`--profile release-jni`) and
  `java/merapi-maven` with it (`-Dmerapi.natives`), and copies the jar to `<jar>`.
* Input `merapi_mode` of the workflow (`MERAPI_MODE` of `run-project.sh`): `in-process` (default) or `fork`. In
  process, `run-project.sh` copies the jar of `MERAPI_MAVEN_JAR` (default: `merapi-maven.jar` at the root of this
  repository) into the local Maven repository as `io.github.roisoleil:merapi-maven:HARNESS-SNAPSHOT`, adds
  `--enable-native-access=ALL-UNNAMED` to `MAVEN_OPTS`, and `enable-ecj-maven.py` sets on every
  `maven-compiler-plugin` of the `pom*.xml` files (also the parents and modules of other names: Jasperreports's
  `core/pom-common.xml`) `<compilerId>merapi</compilerId>`, `<fork>false</fork>`, `forceJavacCompilerUse` and
  `forceLegacyJavacApi` to `false` (a deprecation warning of the plugin, but an inherited `true` would run the
  `javac` of the JDK), the plugin dependency (instead of the `plexus-compiler-*` ones) and version 3.16.0
  when the plugin is older than 3.11.0, after the properties of the pom or, when it has no version or one that they do
  not give, after the effective pom (`help:effective-pom`, computed for this label too; 3.16.0 when it is unknown) (3.16.0 rather than 3.13.0, which patches the `module-info.class` with an ASM that fails on Java 25 class files:
  Slf4j, Oshi). Checked with 3.11.0 and 3.12.1: the native library of Merapi is loaded (and `forceLegacyJavacApi`, which
  these versions do not know, only gives a warning). `merapi-maven` needs `InProcessCompiler` and `JavaxToolsCompiler.newJavaCompiler()` of
  `plexus-compiler-javac` 2.8.7 (plugin 3.9.0; 3.8.1 says `No such compiler 'merapi'`), and the log counts the
  compilations with the `Compiling N source files with merapi [...]` lines, which the plugin prints since 3.11.0
  (MCOMPILER-516; 3.10.1 prints `Compiling N source files to ...`). A newer plugin does not compile like the project's
  own, which the `javac` label keeps, so a plugin of 3.11.0 or later is kept, and an older one also gets
  `<showWarnings>false</showWarnings>`, its default until 3.11.0 (MCOMPILER-457), unless the pom (configuration,
  execution or `maven.compiler.showWarnings`) sets it: `plexus-compiler-javac` then passes `-nowarn`, which hid the
  `[options]` warnings that fail the `-Werror` of Lambda (plugin 3.3) with 3.16.0. The `-J` options of `compilerArgs`, which `plexus-compiler-javac` ignores in process, go
  to `MAVEN_OPTS` as for ECJ (the `--add-exports`/`--add-opens` of Error Prone: Guava; of processors: Immutables).
  When the project forks the compiler, which then runs in the module directory, the `-A` values that are paths
  relative to it get `${project.basedir}/` (Jasperreports). `<executable>` is still the wrapper below: a toolchain would otherwise make the plugin fork
  the `javac` of the JDK. The log counts the compilations (`== Merapi compiled N times: N in the Maven JVM, N in forked
  processes`, from the `Compiling ... with merapi [...]` lines of the plugin) and the compile tasks that still used
  `javac`. `fork` is the former mode, for the coverage of the command line: `<compilerId>javac</compilerId>`,
  `<fork>true</fork>` and `<executable>` the wrapper. The `-Xlint` and `-Werror` behaviour of `javac` differs between
  its command line and `javax.tools`, so the two modes do not always give the same result.
* `scripts/merapi-jdk.sh <merapi binary> <JDK> <directory>` makes a copy of the JDK of the build out of symbolic links
  whose `bin/javac` is a wrapper of Merapi: run as `javac` (Merapi then speaks like `javac`: messages, exit codes), with
  the `JAVA_HOME` of the real JDK, and it appends its arguments to the file of `MERAPI_INVOCATIONS`. Gradle checks that
  the executable of a forked compilation belongs to a JDK, hence the whole JDK and not the binary alone.
* `scripts/run-project.sh <project> merapi merapi` builds the project with the binary of `MERAPI` (default: `merapi`
  at the root of this repository). No patch, no Lombok agent: Maven builds go through `scripts/enable-ecj-maven.py <pom>
  merapi`, which keeps the compiler configuration of every `maven-compiler-plugin` (build, `pluginManagement`,
  profiles, executions) and only sets the compiler (see `merapi_mode` above); Gradle builds get `settings/merapi.init.gradle.kts` in `init.d`, which sets
  `options.fork = true` and `options.forkOptions.executable` on every `JavaCompile` task when `MERAPI_JAVAC` is set (it
  does nothing for the other labels); the JDK project runs the wrapper instead of the `javac` of the JDK. The toolchain
  of `java { toolchain { ... } }` gives way to the executable (Gradle 8.10: Merapi compiles), but a task whose
  `javaCompiler` is set explicitly to another JDK would fail ("Toolchain from `executable` property on `ForkOptions`
  does not match toolchain from `javaCompiler` property"): such a task compiles with its own toolchain, and the log
  says so (`merapi skipped <task>: its toolchain is <JDK>` and `== Merapi skipped N compile tasks`).
* A build where Merapi never compiled anything (only `-version`, the probe of `plexus-compiler-javac` and Gradle) is
  reported as `merapi not used`; the log ends with the number of compilations and their arguments (`== merapi ...`
  lines). A missing binary (Merapi did not build: the `Build Merapi` step does not fail the run) gives `merapi missing`.
* The compile errors are read as for `javac` (Merapi prints the format of `javac` when its output is not a terminal),
  and the compile time comes from the time stamps of the Maven log, as for the other labels. Merapi runs in a process
  of its own in fork mode: the GC figures, the allocated memory and the peak memory are those of the Maven JVM, so they
  do not compare with `javac`, which runs inside it. Merapi is compared with `javac` on the wall, compile and CPU times only
  (`perf-compare.py`, the dashboard).
* Profiles (input `samply`, default `true`): the JFR equivalent for a native compiler is a sampling profiler.
  [samply](https://github.com/mstange/samply) (0.13.1, the release binary checked against its SHA-256) records every
  Merapi process of a merapi build. In process, `run-project.sh` records the whole Maven build in
  `<SAMPLY_DIR>/<project>/maven.json.gz` (250 Hz, `SAMPLY_MAVEN_RATE`; `-XX:+DumpPerfMapAtExit` names the JIT code),
  and the job summary only counts the samples with a frame of Merapi (`samply-top.py --lib merapi`): the native code of
  `libmerapi_jni.so` and the threads it starts. Forked Merapi processes (fork mode, Gradle, the JDK project): with
  `SAMPLY` (the samply binary) and `SAMPLY_DIR`, `run-project.sh` has `merapi-jdk.sh` wrap Merapi in `samply record` (1 kHz, CPU and off-CPU stacks, the symbols resolved at once in a
  `.syms.json` beside each profile), one `<SAMPLY_DIR>/<project>/merapi-<time>-<pid>.json.gz` per compilation (not for
  `-version`). Merapi keeps the stdout and stderr of the build tool; the output of samply goes to a `.log` beside the
  profile, copied into the build log (`== samply` lines). samply 0.13.1 exits 0 whatever the exit code of the command
  on Linux: `scripts/samply-record.sh`, which runs a command under samply in both modes, reads the exit code of the
  command from a pipe of its own. samply only writes the profile once every process that the command started has
  exited: the processes that the command leaves behind (a daemon) are killed 10 seconds after it ended
  (`SAMPLY_LINGER`), and samply 900 seconds after (`SAMPLY_TIMEOUT`, the profile is then lost), so that samply cannot
  hang a build. When samply cannot start, Merapi or the build runs without it (no profile); when samply stops after
  a forked Merapi started, the compilation fails (exit code 3) rather than running twice, and an in-process Maven
  build is built again without profile. The runner needs `kernel.perf_event_paranoid=-1` (`ecj-build.yml` sets it;
  `run-project.sh` records nothing otherwise). The job summary gets the hottest functions of each project (`scripts/samply-top.py`: CPU time of
  the samples, self and total) and the profiles are the `samply-<group>` artifact (14 days) of the job, which the
  project page of the dashboard links when the project recorded profiles. To open one: `samply load
  merapi-....json.gz` (it reads the `.syms.json` beside it), or drop the `.json.gz` on https://profiler.firefox.com
  (addresses only, no function names: prefer `samply load`). The profiler adds its own overhead to the times of the
  build (sampling, then writing the profile and resolving the symbols when Merapi exits): the metrics of a profiled
  build say so (`"profiler": "samply"`), `perf-compare.py` marks its row and warns, and the dashboard shows the ratios
  of the profiled Merapi builds apart (`merapi_profiled_javac_*`, "Merapi under samply vs javac"), never mixed with
  those of `merapi_javac_*`. For clean timings, run with `samply=false`.

The dashboard shows a Merapi column, and the median ratios of Merapi against `javac`, only for a run that has `merapi`
results. A run of main with the `merapi` label is published as a partial run: it does not change the trends.

## Status

[![ECJ Non-regression Builds](https://github.com/RoiSoleil/ecj-non-regression-test/actions/workflows/ecj-matrix.yml/badge.svg)](https://github.com/RoiSoleil/ecj-non-regression-test/actions/workflows/ecj-matrix.yml)
[![Dashboard](https://img.shields.io/badge/dashboard-GitHub%20Pages-2f6fde)](https://roisoleil.github.io/ecj-non-regression-test/)

The goal is that every project compiles with ECJ without any compile error. The
[dashboard](https://roisoleil.github.io/ecj-non-regression-test/) shows, for each run, whether each project compiles
with the released ECJ, the head ECJ and javac, its compile errors grouped by families, and the performance of the
compilers (time, CPU, memory, GC), with the history of the last 60 runs and a page per project. A released or head ECJ
build that gave up on a download, or on a local repository that stayed locked (`download failed`), is shown as
inconclusive and is not counted as a failure of the compiler in the totals and the regressions; the trend of the
projects that do not compile counts every build that did not succeed, inconclusive ones included, so that it compares
with the older runs. A failing ECJ build of a project that javac does not compile either (compile errors) only gets a
"javac fails too" note: it is still counted as a failure. Every number links to the raw file it comes from. Each
failing case has to be analysed one by one: a build configuration problem is fixed in `projects.json` or in the
scripts, a real ECJ bug gets an issue.

### Analysis of the failing projects

| Project | Cause | ECJ issue | Pull request |
|---|---|---|---|
| JDK | generics inference: `MethodHandles` ([#5583](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5583)) and `ClassRemapperImpl` ([#5584](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5584)). [#5585](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5585) and [#5586](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5586) come from the JustJ 25.0.4 sources of every module | [#5583](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5583) to [#5586](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5586) | [#5590](https://github.com/eclipse-jdt/eclipse.jdt.core/pull/5590) (merged, for [#5586](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5586)) |
| Javaparser, Jdbi | a resource directory named like a test class: "The type X collides with a package" | [#4413](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/4413) | [#5628](https://github.com/eclipse-jdt/eclipse.jdt.core/pull/5628) |
| ActiveMQ | `Outer.this.field` read in a lambda: bogus "blank final field may not have been initialized" | [#5593](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5593) | [#5645](https://github.com/eclipse-jdt/eclipse.jdt.core/pull/5645) |
| Curator | anonymous class overriding with the erasure of a type argument: name clash | [#5594](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5594) |  |
| Eclipse Collections | `$deserializeLambda$` exceeds 64 KB with fewer lambdas than javac | [#5595](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5595) | [#5599](https://github.com/eclipse-jdt/eclipse.jdt.core/pull/5599) |
| Guava | 10 errors: a private nested class is not resolved when a static import from a subclass and an enum annotation attribute are combined. 1 error: `Futures.whenAllComplete(ImmutableList<FluentFuture<?>>)` "not applicable" in `ClosingFuture`, independent of [#5596](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5596) (javac accepts it, not reduced yet) | [#5596](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5596) |  |
| Guice | method with two generic parameters not applicable to capture variables bounded by a wildcard type | [#5597](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5597) |  |
| AssertJ, JSqlParser, Quarkus (tests of qute core, arc runtime, classloader commons), Jetty (tests of quic-util, slf4j-impl), Apache Maven (tests of maven-api-settings) | tests of a modular project: ECJ's javax.tools compiler ignores `--patch-module` (`EclipseCompilerImpl.setPaths` does not call `handlePatchModule`), so the tests compile in the unnamed module: "The package X is accessible from more than one module: <unnamed>, X". The batch compiler applies it but writes no class file | not reported yet |  |
| Jackson core | its test `module-info.java` requires `org.assertj.core`, a multi-release jar whose only module descriptor is `META-INF/versions/9/module-info.class`: ECJ reads it only with `--release` | [#2774](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/2774) |  |
| jsoup | `src/main/java11` with its `module-info.java`, patched into the classes compiled before: ECJ does not support `--patch-module` with a class directory | not reported yet |  |
| Apache Maven (maven-xml) | its own `target/classes` is on the module path: ECJ makes an automatic module of a directory that only holds `META-INF/services` files | not reported yet |  |
| Apache Maven (maven-api-di), Quarkus (data processor), Hibernate Validator (annotation-processor) | annotation processors run although `<proc>none</proc>`: plexus-compiler-eclipse up to 2.18.0 does not pass `-proc:none` ([plexus #528](https://github.com/codehaus-plexus/plexus-compiler/issues/528)). Until a release has the fix, `enable-ecj-maven.py` passes `<proc>` as a compiler argument too |  | [plexus #529](https://github.com/codehaus-plexus/plexus-compiler/pull/529) (merged, not released) |
| PMD | 602 errors from this repository: a pom packaging got a compiler plugin (fixed in `enable-ecj-maven.py`, to be confirmed by a run). 6 errors in pmd-java and pmd-apex on the self-typed node API (`getLastChild()`, `ancestors().get(1)`, `descendants()`): probable ECJ bugs, not reduced yet |  |  |
| Camel | this repository: the rewritten poms lost their comments, which camel-package-maven-plugin reads (fixed in `enable-ecj-maven.py`, to be confirmed by a run) |  |  |
| WildFly | the JBoss Logging processor calls `Filer.getResource(CLASS_OUTPUT, ...)` for a file that does not exist: ECJ throws `FileNotFoundException` (the `Filer` specification allows it), javac returns a file object. Worked around with `ecj_compiler_args` (`-AtranslationFilesPath`) |  |  |
| Shiro | Lombok (`@RequiredArgsConstructor`, `@Delegate`) in the tests: Lombok works with ECJ only through its Java agent |  |  |
| Netty | `MethodHandle.invoke` and `invokeExact` (signature polymorphic) "undefined" in netty-common, compiled forked with `release 8`: not reproduced outside the build yet |  |  |
| Tika | `IllegalArgumentException` without a message in the test compilation of tika-pipes-config-store-ignite (pf4j annotation processor): not reproduced yet |  |  |
| ZooKeeper | the ECJ builds do not run the `javacc` and `pre-compile-jute` executions of zookeeper-jute, so the Jute compiler (`Rcc`) is missing: cause not found yet |  |  |

## How it works

1. `scripts/build-ecj.sh` compiles the ECJ batch compiler of an `eclipse.jdt.core` checkout into a jar (a few
   seconds, no Tycho) and gives it a version and the `JavaCompiler` service entry that `plexus-compiler-eclipse` needs.
2. `scripts/enable-ecj-maven.py` switches a Maven build to ECJ (`plexus-compiler-eclipse`) without dropping the
   project's own compiler configuration, in every `pom*.xml`. ECJ runs in the Maven JVM, in the reactor root: when the
   project forks the compiler, which then runs in the module directory, the `-A` values that are paths relative to it
   get `${project.basedir}/` (Jasperreports). Gradle projects use a patch from `patches/`.
3. `scripts/run-project.sh <project> <label> <ECJ version>` builds one project and records its status
   (`results/<project>-<label>.status`) and one normalized line per compile error (`.errors`). A Maven build that never
   printed `Compiling with eclipse` is reported as `ecj not used`.
4. `scripts/compare.py` compares the `baseline` and `head` runs. It fails when the head ECJ gives errors the baseline
   does not, when a project that builds with the baseline does not build with head.
   A project that does not build with the baseline ECJ, or that was not tested at all
   (clone or patch failure), is shown with `⚠️` in the table but does not fail the run: only new problems do.
   Before it fails a run, every suspect project is built a second time, alone in its job, with both compilers (jobs
   `suspects` and `confirm`): a project is a regression only when the second builds show it too. A project that built
   normally the second time is reported as "not reproduced" (a lost runner, a download that failed three times...).

5. `scripts/dashboard-data.py` turns the results of the run into the JSON files of the dashboard, and
   `scripts/publish-dashboard.sh` publishes them with the site (`dashboard/`) on the `gh-pages` branch: summaries of
   the last 60 runs, raw files (`.status`, `.metrics`, `.errors`, build logs) of the last 10.

The workflow `ECJ Non-regression Builds` (`.github/workflows/ecj-matrix.yml`) builds every project three times (baseline ECJ, head ECJ and javac) and ends with a `compare` job. `scripts/plan.py`
packs the short projects in groups of up to 8 per job (the long ones get a job of their own), with the durations of the
last run, and starts the longest jobs first. A matrix cannot generate more than 256 jobs, so the jobs are split in
shards, one call of `ecj-build.yml` per shard: adding projects only takes `projects.json`. A build stops after
90 minutes (`BUILD_TIMEOUT`). The
`ECJ Commit Watcher` workflow (`ecj-check.yml`) runs it every night when `eclipse.jdt.core` has a new commit; a
successfully tested commit gets a `tested/<sha>` tag, a failing run is retried the next night.

### Reliability

A run must only fail for the compiler. Besides the second build of the suspect projects:
* the environment is fixed: the runner image (`ubuntu-24.04`), Maven (3.9.9) and the exact JDK of each feature
  release (`jdks.json`). A new JDK update changes the results (removed APIs, a source level the baseline ECJ does not
  know): update `jdks.json` in a commit of its own, with the archive and checksum of the update in
  `jdk-downloads.json`, and check its run. The JDK comes straight from the GitHub releases of Adoptium:
  `api.adoptium.net`, which `setup-java` asks for the build of an update, blocks some runners behind Cloudflare.
  Every Monday, the JDK Update Check workflow (`scripts/check-jdks.sh`) keeps the issue "JDK updates to pin" open
  while an update or a new feature release is out, with the entries to paste, or while a pinned archive cannot be
  downloaded any more;
* every download is tried again: the clone of a project and of `eclipse.jdt.core` (3 times), the JDK, Maven and
  the baseline ECJ (`curl --retry 5`), the dependencies of a build (3 builds when the log shows a network error). A
  build that still fails after its last attempt (the third, or the only one of a `no_rebuild` project) gets the status
  `download failed` (a dependency could not be downloaded, or the local repository stayed locked: not tested, no
  regression) only when its `[ERROR]` lines (or Gradle's `> ...` causes) show one of these transient errors, the same
  that make the script build again: `status code 429` or `5xx` (`status code: 503`, Gradle's `Received status code
  429`), `Could not acquire lock(s)`, `Could not acquire read lock` or `Could not acquire write lock` (older Maven
  Resolver versions), `Connection reset`, `Connection timed out`, `Connect timed out` or `Read timed out` (either
  case), `Premature end of Content-Length`; and when the log has no compile error or compiler crash (`COMPILATION
  ERROR`, `Compilation failure`, `Compilation failed`, `Fatal error compiling`, javac or ECJ diagnostics, `internal
  compiler error`, `Unknown source: java.lang.*`), no failed goal other than the resolution of dependencies or of a
  plugin (maven-compiler-plugin included: only the resolution of its own dependencies), and every Gradle failure block
  (`* What went wrong:` up to `* Try:`) is a `Could not resolve ...` with one of these errors. `Could not find
  artifact` (Gradle's `Could not find`), `Failure to find`, `was cached in the local repository`, `was not found in
  ... during a previous attempt`, `Could not resolve host`, `Unknown host` (`UnknownHostException`), `Name or service
  not known`, `Temporary failure in name resolution`, `Connection refused`, the other 4xx and Maven's http blocker may
  be permanent: a build with one of them in these lines stays `build failed`. The plugins that only repo.eclipse.org
  has (`settings/m2-seed.txt`, one `groupId:artifactId[:packaging[:classifier]]:version repository-url` per line,
  blank lines and lines starting with `#` ignored: the Eclipse Dash license plugin) are kept in a cache
  (`m2-seed-<hash of settings/m2-seed.txt and scripts/seed-m2.sh>-<hash of the contents of its files>`): the
  `build-ecj` job restores the latest one, downloads the entries that it misses or whose jar is not a valid archive
  (`scripts/seed-m2.sh`), saves it again when its contents changed, even if an entry failed (a warning of the run
  names it), and every build job copies it into its local Maven repository, so that an outage of repo.eclipse.org does
  not fail the builds;
* the `pre` command of a project (projects.json) is tried 3 times; when the third attempt fails too, the project
  gets the status `pre failed` (not tested, no regression) instead of building an unprepared project;
* the Gradle builds (JavaHamcrest, the Gradle modules of Quarkus) download from the same Google mirror of Maven
  Central as Maven: on CI, `settings/mirror.init.gradle.kts` is installed in `~/.gradle/init.d` (or
  `$GRADLE_USER_HOME/init.d`); it puts the mirror before the Gradle Plugin Portal (which redirects the artifacts of
  Maven Central to repo.maven.apache.org) and replaces Maven Central in the repositories of the builds (from Gradle
  6.0; the repositories of `dependencyResolutionManagement` from 6.8; an older Gradle is left as it is). It is a
  Kotlin DSL script, which Gradle compiles with the Kotlin compiler of the `.gradle.kts` scripts of the builds: the
  Groovy of Gradle 9.7.0 cannot read the classes of JDK 27 ("Unsupported class file major version 71"), and it calls
  the API of Gradle 6.0 and 6.8 by reflection, behind its version checks. A build that fails in the script (its
  failure names `mirror.init.gradle.kts`: a Gradle that cannot compile or run it on the JDK of the build) is built
  again without it;
* a build stops after 90 minutes, so that a hanging build cannot hold its job until the 6-hour limit of GitHub.

## Run it

*Actions > ECJ Non-regression Builds > Run workflow*

* `ecj_ref`: branch, tag or commit of `eclipse.jdt.core` (a pull request head works: `refs/pull/<n>/head`).
  Default: `master`.
* `baseline`: released ECJ version to compare with (default: the latest release on Maven Central).
* `baseline_ref`: branch, tag or full commit SHA of `eclipse.jdt.core` to build the baseline ECJ from, instead of a
  release: for a pull request, the commit it branched from (`git merge-base`), not its target branch, which may have
  moved on, against its head as `ecj_ref` (such a run does not publish the dashboard).
* `bytecode`: `report` compares the class files of the baseline and head builds, `fail` also fails the run when they
  differ (only with `baseline_ref`): for a change that must not change the generated code. Every build lists the SHA-256
  of its class files compiled from Java sources (`scripts/class-digests.py`, a few seconds: not those of Clojure,
  Kotlin, Groovy..., whose output can change with the state of the JVM); the two builds of a project are compared when
  both succeeded.
  With `baseline_ref`, the projects whose class files differ (at most 30) are built a second time with both compilers
  (against a release, every project differs: no second builds), and a class file that
  differs between the two builds of one compiler (a time stamp in a generated source...) is ignored and listed, even if
  the compiler also changed it, and the summary shows a `javap -v -p -c` diff of the others (`scripts/bytecode.py`; at
  most 3 per project, among the 20 class files that the second builds keep). A build that failed is compared by
  `compare.py`, not here. Default: off.
  The second builds of a project whose class files differ also run its tests, when `projects.json` gives a `test`
  command (100 projects, chosen by the calibration run 43398386882: their suites pass with the released and the head ECJ, in 22 seconds for the median one and at most 8 minutes; left out: the suites that fail with both compilers, time out, run no test, or whose tests depend on the network or on the order of the runs): a test that fails with the head ECJ and not with the
  baseline one is a regression (`scripts/tests-compare.py`; a failing test is run once more, the tests that fail with
  both compilers are left out), and with `fail` it fails the run. Only these projects run their tests: identical class
  files need no test run.
* `projects`: comma separated names, for example `Quarkus,Camel`. Default: all projects. To try new
  projects, add them to `projects.json` on a branch and run the workflow on that branch (`labels=javac` first, then
  all three), so that main only has projects that build.
* `jdk`: JDK of the builds, unless a project gives its own (`"jdk"` in `projects.json`). Default: 27.
* `labels`: `baseline`, `head`, `javac`, `merapi` (default: the first three; a run with a selection of labels does not publish the dashboard, except as a partial run when it has `merapi`). `javac` alone tries new
  projects. `merapi` builds Merapi in the `build-ecj` job and builds the projects with it, like the other compilers:
  without `projects`, it builds every project (or, with `failed_from`, its failed projects among them), with all its
  labels: `labels=javac,merapi` compares Merapi with `javac` on them. The nightly runs never build it.
* `merapi_ref`: branch, tag or commit of [RoiSoleil/merapi](https://github.com/RoiSoleil/merapi) for the `merapi`
  label: a branch, a tag, a full commit SHA, or a short one of a commit of a branch. Default: `main`.
* `same_runner`: with the labels `javac` and `merapi`, one job per group builds each project with both compilers, one after
  the other on the same machine (`scripts/same-runner.sh`), instead of two jobs that often get different CPUs. The
  compiler that goes first depends on the name of the project and on the parity of the run number: about half of the projects
  each, swapped from one run to the next. `alternate` costs no more than two jobs, but the second build finds the
  dependencies in `~/.m2` and in the disk cache: its wall time does not compare with the first one, and its compile time is
  a little better. `warm` first builds the project with `javac` without measuring it, so that both builds start alike,
  for up to 50 % more runner time (Merapi alone may still download its own plugin dependencies). The projects that install into
  `~/.m2` (`mvn install`, `pre`) keep a job per label: the second compiler would find the class files of the first one. Default: a
  job per label.
* `tests`: `all` runs the test command of every build (each project in a job of its own), to calibrate new `test`
  commands with `labels=baseline,head`; such a run of main is published on the dashboard as a partial run, which shows
  the results of the tests and the projects whose tests fail only with the head ECJ. Default: only the second builds
  of the projects whose class files differ run their tests (see `bytecode`).
* `failed_from`: id of an earlier run on the dashboard: only its projects whose build failed or is missing with one of
  the `labels` are built (among `projects`, if given), for example after fixing `projects.json` or the scripts.
  Default: every project.
* `jfr`: `true` (default) records a [Java Flight Recording](https://dev.java/learn/jvm/jfr/) of each build with the head ECJ.

Each head job uploads its recording as the artifact `jfr-<project>` (kept 14 days, at most 300 MB per project,
`profile` settings raised to the maximum: CPU sample every 5 ms, 1000 allocation samples per second, stacks of 2048 frames,
1 ms thresholds for I/O, locks and JIT, old object samples; see `scripts/run-project.sh` and its `JFR_*` environment
variables; the overhead has not been measured yet, expect a few %). Download it from the run page and open it with JDK Mission Control or
`jfr print --events jdk.ExecutionSample <file>.jfr`. ECJ runs inside the Maven JVM (and inside the `java` process of the
JDK project); the Gradle project (JavaHamcrest) is not recorded.

The summary of each job shows the table of the run and, for each project, the new and the vanished errors.

Locally (JDK 27, or the JDK of the `jdk` field of the project, Maven 3.9.9 or later, `jq`):

```bash
scripts/build-ecj.sh ~/git/eclipse.jdt.core ecj-head.jar
mvn -B -q install:install-file -Dfile=ecj-head.jar -DgroupId=org.eclipse.jdt -DartifactId=ecj \
    -Dversion=HEAD-SNAPSHOT -Dpackaging=jar
scripts/run-project.sh ApacheCommonsLang baseline 3.46.100
scripts/run-project.sh ApacheCommonsLang head HEAD-SNAPSHOT
python3 scripts/compare.py results baseline head
python3 -m unittest discover -s tests
```

With Merapi (Rust and Cargo too):

```bash
scripts/build-merapi.sh ~/git/merapi merapi
scripts/run-project.sh CommonsCli javac javac
scripts/run-project.sh CommonsCli merapi merapi
python3 scripts/perf-compare.py results javac merapi
```

The JDK project needs a JDK with `lib/src.zip`; otherwise set `JDK_SRC_DIR` to a directory with one folder per module
(and `JDK_MODULES` to choose the modules).

## Known limits

* The projects are built with JDK 27, or the JDK of their `jdk` field in `projects.json`: the JDK project compiles the
  sources of JDK 25, since the baseline ECJ supports Java 26 at most.
* A new project is added only if it builds with `javac` on this setup (no network service, no native toolchain).
  Tried and not kept yet: needing `install` instead of `compile` (`has not been packaged yet`): Karaf, MINA SSHD,
  OpenJPA, TomEE, Maven Resolver, OpenWebBeans, MapStruct; other build problems with javac: see the history of
  `projects.json`.
* 49 projects build with javac on JDK 21 only (`"jdk": "21"`). 136 candidates added on 2026-11-02 and 03 did not build with javac
  on JDK 21 nor 27 and were removed (list in the history of `projects.json`).
* Projects that need javac internals cannot build with ECJ and were removed: JQF (`com.sun.tools.javac.main.Main`),
  Bucket4j and Tika (Ignite's annotation processor calls `com.sun.source.util.Trees.instance`), Heritrix3 (its
  `BeanDocProcessor` calls `Trees.instance`), Cobalt (its protobuf `ProtobufJavacPlugin` calls `Trees.instance`),
  Fastjson2 (its annotation processor needs `JavacProcessingEnvironment` and `TreeMaker`).
* Istock was removed: its old maven-compiler-plugin 2.3.2 silently reported success with no class file with javac, and
  its Lombok 1.18.10 is incompatible with JDK 21; the Merapi label exposed the failing annotation processor.
* With JDK 27, ECJ fails on projects that it compiles on JDK 21: APIs removed after the release of the project
  ([#5660](https://github.com/eclipse-jdt/eclipse.jdt.core/issues/5660): javax.tools ignores `--release`, fixed by
  [#5663](https://github.com/eclipse-jdt/eclipse.jdt.core/pull/5663)), and module errors ("The package ... conflicts with a
  package accessible from another module", "... cannot be resolved to a module") not analysed yet.
* Joda-Time is not tested: its sources are Java 1.5, which a current ECJ no longer accepts.

* Only the root `pom.xml` is switched to ECJ. A module that sets its own `compilerId` (or a profile-scoped compiler
  plugin) still compiles with javac; the run only checks that at least one module reported `Compiling with eclipse`.
* Gradle projects (JavaHamcrest) are not checked for ECJ use.
* Errors are compared as `path:line message`; a reworded diagnostic shows as one new and one vanished error.
* A project that already fails with the baseline ECJ (Eclipse Collections: `$deserializeLambda$` exceeds 64 KB) only
  detects new compile error lines, not new crashes.
* The head ECJ is built from the batch compiler sources only, with a fake version `3.99.0`. The annotation processing
  classes are compiled with JDK 25 and run on the JDK of the build.

This repository was written with the help of Claude (AI).

## License

Eclipse Public License 2.0 ([`LICENSE`](LICENSE), SPDX `EPL-2.0`). The projects of the corpus keep their own licenses: this
repository only holds their names, URLs and commits, and the patches in `patches/`.
