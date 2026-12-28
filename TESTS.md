# Unit tests: javac against Merapi

The builds of this repository run with `-DskipTests`: they say that a project compiles, not that the compiled code
behaves the same. The workflow `Unit tests, javac against Merapi` (branch `tests-comparison`) compiles the code and the
tests of a project with both compilers, runs its unit tests on both sides and compares the results test by test.

## Choice of the projects

This rule, `tests-sample.json` and `scripts/tests-plan.py` were committed before any result was known.

* Population: the 999 projects of `projects.json`. The two that Maven does not build (JDK, JavaHamcrest) have no
  surefire run: 997 are left.
* Fixed list: 20 libraries chosen by name because they are well known and have large test suites (`fixed` in
  `tests-sample.json`).
* Random draw: 40 of the 977 others, the first ones in the order of `sha256("<seed>:<name>")`. The seed is the SHA of
  the Merapi commit under test, which nobody chose for this purpose.
* A larger sample takes the next projects in the same order: `drawn` is the only value that changes.
* No project leaves the sample afterwards. One that gives no comparison (clone failure, no test, timeout...) stays in
  the report with its reason, and is counted.

## Both sides of a project

`scripts/tests-project.sh` runs both sides in one job, on one machine, in the same directory, with the same JDK, local
Maven repository and commit.

* The poms are rewritten once, by `enable-ecj-maven.py <pom> merapi`, then copied for each run. The `javac` side gets
  the same poms with `<compilerId>javac</compilerId>` and the `<executable>` of the JDK: `pom-difference.txt` of each
  project shows that nothing else differs. The version of maven-compiler-plugin (3.16.0 for both when the project has one
  older than 3.11.0), the processors and their options (Error Prone is dropped for both) are thus the same.
* The command is the one of `projects.json` without `-DskipTests`, with the phase `test` instead of
  `compile test-compile` (projects built with `install` keep it, with `-DskipITs`): surefire only, no failsafe.
* `-Dmaven.test.failure.ignore=true`, alphabetical order of the test classes, no rerun by surefire, fixed seeds for the
  random orders of JUnit and of RandomizedRunner, `TZ=UTC`, `LC_ALL=C.UTF-8`.
* 40 minutes at most for each run. A killed run only compares the tests that it finished (`partial` in the report).
* Between two runs: what the project installed in the local repository, the remaining Java processes, the containers and
  the new files of `/tmp` are deleted.

## Proof of the compiler

A project counts as `same` only when, for each run:

* the log of maven-compiler-plugin names the expected compiler for every compilation, and no other one;
* the class loading log of the JVM of Maven shows the classes of Merapi on its side, and never
  `com.sun.tools.javac.jvm.Items`, which `javac` loads when it generates code. Merapi runs the annotation processors in
  the front end of `javac` and can hand a compilation over to it: this check catches such a compilation, which the log of
  Maven does not show. The `javac` side must load that class, so the check is known to work in each project;
* no other compiler of Java sources (AspectJ, Scala, Takari, Tycho, Groovy-Eclipse) ran.

Otherwise the project is `not proven`. The class files of both sides are also compared (SHA-256).

## Comparison

Each test (module, class, name) is passed, failed, error, skipped or absent. Addresses in names (`@1b2c3d`) are masked.
When a test or the end of the build differs, both sides run twice more, in alternate order. A test that gives one
result in the three runs of `javac`, and another one in the three runs of Merapi, is a difference. A test that changes
between the runs of one compiler is unstable. A difference without three runs of each side is `unconfirmed`.

A project without any executed test is `excluded`, not `same`. A stable difference still has to be explained by hand: it
may come from the environment.

## Run it

A push on the branch `tests-comparison` starts the workflow: at most 12 jobs at a time, one per project. The artifact
`report` has the summary, `tests-<project>` the logs, the results of every test and the class files that differ.
