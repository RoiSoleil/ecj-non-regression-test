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
