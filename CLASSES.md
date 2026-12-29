# Class files: javac against Merapi

The workflow `Class files, javac against Merapi` (branch `classes-comparison`) compiles the code and the tests of the
999 projects with both compilers, without running any test, and compares every class file. Both sides of a project
share the job, the directory, the JDK, the poms and the proof of the compiler described in [TESTS.md](TESTS.md)
(`scripts/sides.sh`); the command is the one of `projects.json`.

* `scripts/classes-run.sh <tag or commit>` starts a run with any version of Merapi (`--projects a,b` for some projects,
  `--previous <run>` for the run to compare with). A tag that has a release is tested with its published archive,
  checked against `SHA256SUMS`; any other version is built.
* `classes-run.json`: the version of Merapi, the projects (empty: all of them) and the first run to compare with, for a
  push: a push that changes this file also starts a run.
* `classes-weights.json`: class files and build times of the run 52141068671. The projects with the most class files
  start first; the short ones share a job.

## Comparison

`scripts/classes-compare.py` reads each pair of class files whose bytes differ and compares everything but the
encoding: jump targets become instruction indexes, constants are compared by value, stack map frames are expanded.
These differences, which cannot change the behaviour, are normalized, and counted in the report:

* line numbers, local variable tables, order of `InnerClasses`, position of `Deprecated`, order of the constant pool;
* `goto_w` and `ldc_w` instead of `goto` and `ldc`, encoding of the stack map frames;
* numbering of the `access$NNN` methods: each one is named after its flags, descriptor and code, so that a call to the
  wrong accessor is still a difference.

All the rest is reported: instructions, exception tables, flags, descriptors, signatures, annotations, constants,
bootstrap methods, synthetic members, order of the members.

* A project with remaining differences is compiled once more with `javac`. A difference that `javac` alone shows too is
  counted as non-deterministic, member by member.
* The JVM links, and so verifies, the remaining class files of both sides with the class path of their compilation. A
  class file that it rejects on the Merapi side only is listed. The class files are not initialized.
* `scripts/classes-selftest.py` checks that provoked differences are found and that neutral ones are normalized. The
  workflow runs it before the builds.

## Results

`causes.md` sorts the class files that still differ by cause, those that may change the behaviour first, and compares
them with the last complete run: newly different, repaired, by cause (`scripts/classes-causes.py`). The causes are
deduced from the differences: they say what to look at, not that a program behaves differently.

The artifact `report` has the summary; `classes-<id>` has, for each project of the job, `verdict.json` and
`pairs.tar.gz`: the class files that still differ (at most 300 of each project, one of each kind of difference first).
A project compiles in 60 minutes at most for each side.
