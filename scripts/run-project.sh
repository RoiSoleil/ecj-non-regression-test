#!/usr/bin/env bash
# Builds one project with a given ECJ and records the status and the compile errors.
# usage: run-project.sh <project name> <label> <ecj version in the local Maven repository, or "javac">
# With the version "javac" the project is built with the running JDK's javac, no ECJ, no patch (its own ECJ compiler
# plugins get javac back: enable-ecj-maven.py <pom> javac): it is the reference for the performance comparison (scripts/perf-compare.py).
# The project is described in projects.json (url, ref, cmd, optional patch).
set -uo pipefail

NAME="$1"
LABEL="$2"
ECJ_VERSION="$3"
# everything below uses paths that the shell and the native programs both understand (D:/a/... on Windows)
. "$(dirname "$0")/platform.sh"
if [ "$PLATFORM_OS" = windows ]; then
  HOME="$(native_path "$HOME")"
  export HOME
  [ -z "${JFR_FILE:-}" ] || JFR_FILE="$(native_path "$JFR_FILE")"
  [ -z "${MERAPI_MAVEN_JAR:-}" ] || MERAPI_MAVEN_JAR="$(native_path "$MERAPI_MAVEN_JAR")"
fi
ROOT="$(native_path "$(pwd)")"
CONFIG="$ROOT/projects.json"

field() { jq -r --arg n "$NAME" ".[] | select(.name==\$n) | .$1 // empty" "$CONFIG"; }
URL="$(field url)"
REF="$(field ref)"
CMD="$(field cmd)"
SUBDIR="$(field dir)"
PATCH="$(field patch)"
OVERRIDE_ARGS="$(field override_compiler_args)"
NO_MODULE_PATH="$(field no_module_path)"
ECJ_ARGS="$(field ecj_compiler_args)"
PRE="$(field pre)"
NO_REBUILD="$(field no_rebuild)"

mkdir -p "$ROOT/logs" "$ROOT/results" "$ROOT/work"
LOG="$ROOT/logs/$NAME-$LABEL.log"
DIR="$ROOT/work/$NAME-$LABEL"
# when the class files of the baseline and head builds are compared (bytecode input), the same directory for both: a
# generated source that holds the path of the build directory must not make them differ. The workflow never builds two
# labels of one project on the same runner.
if [ -n "${CLASS_DIGESTS:-}" ]; then
  DIR="$ROOT/work/$NAME"
  # released when the script ends, even when it is killed (the build does not inherit it: a Gradle daemon would keep it)
  exec 9>"$DIR.lock"
  # no flock on macOS and Windows
  ! command -v flock >/dev/null || flock -n 9 || { echo "another build of $NAME uses $DIR" | tee -a "$LOG" >&2; exit 1; }
fi
: > "$LOG"

rm -rf "$DIR"
# the next projects of the job need the disk space, also after an early exit (clone or patch failed)
trap 'cd "$ROOT" && rm -rf "$DIR" "$DIR.jvm-args" "$DIR.effective-pom.xml" "$DIR.effective-pom-javac.xml" "$DIR.effective-start" "$DIR.attempt-start" "$DIR.merapi-jdk" "$DIR.merapi-invocations"' EXIT
if [ -n "$URL" ]; then
  git init -q "$DIR"
  git -C "$DIR" remote add origin "$URL"
  # GitHub answers a fetch with an error now and then (a 5xx, a reset connection): try 3 times
  for attempt in 1 2 3; do
    git -C "$DIR" fetch -q --depth 1 origin "${REF:-HEAD}" >>"$LOG" 2>&1 && break
    # a pinned commit or a repository that no longer exists fails at once
    if [ "$attempt" = 3 ] || tail -5 "$LOG" | grep -q -i -E "not our ref|couldn't find remote ref|repository '.*' not found|Repository not found|could not read Username|Authentication failed"; then
      echo "clone failed" > "$ROOT/results/$NAME-$LABEL.status"
      exit 0
    fi
    echo "== fetch failed, attempt $attempt" >>"$LOG"
    sleep 30
  done
  git -C "$DIR" checkout -q FETCH_HEAD >>"$LOG" 2>&1
  git -C "$DIR" log --oneline -1 >> "$LOG"
else
  # projects without a repository (the JDK sources) work in an empty directory
  mkdir -p "$DIR"
fi

REPO_ARGS="-gs $ROOT/settings/google-mirror.xml -Daether.enhancedLocalRepository.trackingFilename=_harness.repositories"
REPO_ARGS="$REPO_ARGS -Daether.syncContext.named.time=120 -Daether.syncContext.named.retry=3 -Daether.syncContext.named.retry.wait=2000"
# two builds at a time on the runner (SHARED_RUNNER): the Maven processes lock the local repository between them
[ -z "${SHARED_RUNNER:-}" ] || REPO_ARGS="$REPO_ARGS -Daether.syncContext.named.factory=file-lock -Daether.syncContext.named.nameMapper=file-hgav"
# the ECJ jar itself, for projects that run the batch compiler directly
if [ "$ECJ_VERSION" = javac ] || [ "$ECJ_VERSION" = merapi ]; then
  ECJ_JAR=""
else
  ECJ_JAR="$HOME/.m2/repository/org/eclipse/jdt/ecj/$ECJ_VERSION/ecj-$ECJ_VERSION.jar"
  [ -f "$ECJ_JAR" ] || mvn -B -q $REPO_ARGS dependency:get -Dartifact="org.eclipse.jdt:ecj:$ECJ_VERSION" >>"$LOG" 2>&1
fi
export ECJ_JAR ROOT
export MVNW_REPOURL=https://maven-central.storage-download.googleapis.com/maven2
if [ "${GITHUB_ACTIONS:-}" = true ] && ! grep -q 'oss\.sonatype\.org' /etc/hosts; then
  if [ "$PLATFORM_OS" = windows ]; then
    HOSTS="$(cygpath -u "$SYSTEMROOT")/System32/drivers/etc/hosts"
    grep -q 'oss\.sonatype\.org' "$HOSTS" || printf '\r\n127.0.0.1 oss.sonatype.org\r\n' >> "$HOSTS" || true
  else
    echo "127.0.0.1 oss.sonatype.org" | sudo tee -a /etc/hosts >/dev/null || true
  fi
fi
[ -z "$OVERRIDE_ARGS" ] || export ECJ_OVERRIDE_COMPILER_ARGS=1
[ -z "$NO_MODULE_PATH" ] || export ECJ_NO_MODULE_PATH=1
export ECJ_COMPILER_ARGS="$ECJ_ARGS"   # always set: a value left in the environment must not reach another project
export MERAPI_JAVAC="" MERAPI_INVOCATIONS="" MERAPI_MODE="${MERAPI_MODE:-in-process}" MERAPI_MAVEN_VERSION=HARNESS-SNAPSHOT
if [ "$ECJ_VERSION" = merapi ]; then
  JDK_HOME="${JAVA_HOME:-$(dirname "$(dirname "$(realpath "$(command -v java)")")")}"
  SAMPLY_PREFIX=""
  if [ -n "${SAMPLY_DIR:-}" ] && [ -n "${SAMPLY:-}" ] && { [ "$PLATFORM_OS" != linux ] || [ "$(cat /proc/sys/kernel/perf_event_paranoid 2>/dev/null || echo 4)" -le -1 ]; }; then
    mkdir -p "$SAMPLY_DIR/$NAME"
    SAMPLY_PREFIX="$SAMPLY_DIR/$NAME/merapi"
  fi
  if ! MERAPI_JAVAC="$(SAMPLY_PREFIX="$SAMPLY_PREFIX" bash "$ROOT/scripts/merapi-jdk.sh" "${MERAPI:-$ROOT/merapi$EXE}" "$JDK_HOME" "$DIR.merapi-jdk" 2>>"$LOG")"; then
    echo "merapi missing" > "$ROOT/results/$NAME-$LABEL.status"
    exit 0
  fi
  MERAPI_INVOCATIONS="$DIR.merapi-invocations"
  : > "$MERAPI_INVOCATIONS"
  echo "== Merapi $("$MERAPI_JAVAC" -version 2>&1 | head -1): $MERAPI_JAVAC" >>"$LOG"
  if [ "$MERAPI_MODE" = fork ]; then
    echo "== Merapi mode fork: the Maven compiler plugin forks $MERAPI_JAVAC" >>"$LOG"
  else
    MERAPI_MAVEN_JAR="${MERAPI_MAVEN_JAR:-$ROOT/merapi-maven.jar}"
    MERAPI_MAVEN_DIR="$HOME/.m2/repository/io/github/roisoleil/merapi-maven/$MERAPI_MAVEN_VERSION"
    if [ -f "$MERAPI_MAVEN_JAR" ]; then
      mkdir -p "$MERAPI_MAVEN_DIR"
      cp "$MERAPI_MAVEN_JAR" "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.jar.$$"
      mv -f "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.jar.$$" "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.jar"
      echo "<project xmlns=\"http://maven.apache.org/POM/4.0.0\"><modelVersion>4.0.0</modelVersion><groupId>io.github.roisoleil</groupId><artifactId>merapi-maven</artifactId><version>$MERAPI_MAVEN_VERSION</version></project>" > "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.pom.$$"
      mv -f "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.pom.$$" "$MERAPI_MAVEN_DIR/merapi-maven-$MERAPI_MAVEN_VERSION.pom"
      echo "== Merapi mode in-process: compilerId merapi of io.github.roisoleil:merapi-maven:$MERAPI_MAVEN_VERSION ($(sha256sum "$MERAPI_MAVEN_JAR" | cut -c1-16)) in the Maven JVM" >>"$LOG"
    else
      echo "== no merapi-maven jar at $MERAPI_MAVEN_JAR" >>"$LOG"
      if grep -qE '(^|[ /;&(])mvnw?( |$)' <<<"$CMD"; then
        echo "merapi missing" > "$ROOT/results/$NAME-$LABEL.status"
        exit 0
      fi
    fi
  fi
fi
# projects that ask for a toolchain (HttpComponents wants a JDK 8) get the running JDK
if [ -n "${CI:-}" ] && [ -n "${JAVA_HOME:-}" ]; then # only on CI: this file also tells Tycho which JDK to use on a developer machine
  mkdir -p "$HOME/.m2"
  {
    echo '<toolchains>'
    for v in 8 11 17 21 25 26 27; do
      echo "  <toolchain><type>jdk</type><provides><version>$v</version><vendor>temurin</vendor></provides><configuration><jdkHome>$JAVA_HOME</jdkHome></configuration></toolchain>"
    done
    echo '</toolchains>'
  } > "$HOME/.m2/toolchains.xml.$$"
  # renamed in one step: a build running next to this one (SHARED_RUNNER) may be reading the file
  mv -f "$HOME/.m2/toolchains.xml.$$" "$HOME/.m2/toolchains.xml"
fi
GRADLE_MIRROR_SCRIPT="${GRADLE_USER_HOME:-$HOME/.gradle}/init.d/mirror.init.gradle.kts"
if [ -n "${CI:-}" ]; then
  mkdir -p "$HOME/.groovy"
  cp "$ROOT/settings/grapeConfig.xml" "$HOME/.groovy/grapeConfig.xml.$$"
  mv -f "$HOME/.groovy/grapeConfig.xml.$$" "$HOME/.groovy/grapeConfig.xml"
  mkdir -p "$(dirname "$GRADLE_MIRROR_SCRIPT")"
  cp "$ROOT/settings/mirror.init.gradle.kts" "$GRADLE_MIRROR_SCRIPT.$$"
  mv -f "$GRADLE_MIRROR_SCRIPT.$$" "$GRADLE_MIRROR_SCRIPT"
fi
cd "$DIR/${SUBDIR:-.}"

if [ "$ECJ_VERSION" = javac ] || [ "$ECJ_VERSION" = merapi ]; then
  : # no patch: javac is the default compiler of every build, and the poms are rewritten below
elif [ -n "$PATCH" ] && [ -f "$ROOT/patches/$PATCH" ]; then
  # hand written patches name the ECJ version SNAPSHOT
  sed -e "s/<version>SNAPSHOT<\/version>/<version>$ECJ_VERSION<\/version>/" -e "s/@ECJ_VERSION@/$ECJ_VERSION/" "$ROOT/patches/$PATCH" > "$DIR/ecj.patch"
  if ! git -C "$DIR" apply "$DIR/ecj.patch" >>"$LOG" 2>&1; then
    echo "patch failed" > "$ROOT/results/$NAME-$LABEL.status"
    exit 0
  fi
fi
# The Develocity (Gradle Enterprise) Maven extension reads the poms and fails on the rewritten ones (James), and its
# build cache could skip a compilation that this test must measure: it is removed, for every label, with the
# extensions that build on it (Quarkus's quarkus-project-develocity-extension, which otherwise breaks the
# configuration of surefire).
# (Maven looks for .mvn from the build directory up to the root of the repository)
for extensions in "$DIR/.mvn/extensions.xml" .mvn/extensions.xml; do
  [ -f "$extensions" ] && grep -q -i -E 'com\.gradle|develocity' "$extensions" || continue
  if python3 - "$extensions" <<'PY'
import re, sys
path = sys.argv[1]
text = open(path).read()
def develocity(block):
    group = re.search(r'<groupId>\s*([^<\s]+)\s*</groupId>', block)
    artifact = re.search(r'<artifactId>\s*([^<\s]+)\s*</artifactId>', block)
    return bool(group and group.group(1) == 'com.gradle') or bool(artifact and 'develocity' in artifact.group(1).lower())
cleaned = re.sub(r'\s*<extension>.*?</extension>', lambda m: '' if develocity(m.group(0)) else m.group(0), text, flags=re.S)
open(path, 'w').write(cleaned)
sys.exit(0 if cleaned != text else 1)
PY
  then
    echo "== Develocity extension removed from $extensions" >>"$LOG"
    DEVELOCITY_REMOVED=1
  fi
done
# Without the extension, surefire reads the <predictiveSelection> block that the extension takes out of its
# <properties> as a property, and fails ("Missing name in properties": Quarkus build-parent, even with -DskipTests)
if [ -n "${DEVELOCITY_REMOVED:-}" ]; then
  grep -rlZ --include=pom.xml --exclude-dir=src --exclude-dir=target '<predictiveSelection>' "$DIR" 2>/dev/null |
    xargs -0 -r python3 -c '
import re, sys
for path in sys.argv[1:]:
    text = open(path).read()
    open(path, "w").write(re.sub(r"\s*<predictiveSelection>.*?</predictiveSelection>", "", text, flags=re.S))
' && echo "== <predictiveSelection> removed from the poms" >>"$LOG"
fi
# a command that prepares the project (Logback needs the SNAPSHOT of SLF4J it is developed with)
if [ -n "$PRE" ]; then
  for attempt in 1 2 3; do
    (export MAVEN_ARGS="$REPO_ARGS -Daether.connector.http.retryHandler.count=6 -Daether.connector.http.retryHandler.interval=15000 -Daether.connector.http.retryHandler.serviceUnavailable=429,503"; export MAVEN_CONFIG="$MAVEN_ARGS"; eval "$PRE") >>"$LOG" 2>&1 && break
    echo "pre command failed (attempt $attempt)" >>"$LOG"
    if [ "$attempt" = 3 ]; then
      echo "pre failed" > "$ROOT/results/$NAME-$LABEL.status"
      exit 0
    fi
    sleep 60
  done
fi
LOMBOK=""
LOMBOK_JAR=""
CP_AGENT=""
if [ "$ECJ_VERSION" != javac ] && [ "$ECJ_VERSION" != merapi ] && { grep -rlq --include=pom.xml 'org.projectlombok' "$DIR" 2>/dev/null \
    || grep -rlqE --include='*.java' '^import (static )?lombok\.|@lombok\.' "$DIR" 2>/dev/null; }; then
  LOMBOK=1
  LOMBOK_JAR=$(bash "$ROOT/scripts/lombok-agent.sh" "$HOME/.cache/lombok-agent" 2 2>>"$LOG") || LOMBOK_JAR=""
  if [ -n "$LOMBOK_JAR" ] && [ -f "$ECJ_JAR" ] && ! { [ -n "$PATCH" ] && [ -f "$ROOT/patches/$PATCH" ]; }; then
    CP_AGENT=$(bash "$ROOT/scripts/ecj-cp-agent.sh" "$HOME/.cache/ecj-cp-agent" 2>>"$LOG") || CP_AGENT=""
  fi
fi
export ECJ_LOMBOK="${CP_AGENT:+1}"
export ECJ_JVM_ARGS_FILE="$DIR.jvm-args"
rm -f "$ECJ_JVM_ARGS_FILE" "$DIR.effective-pom.xml" "$DIR.effective-pom-javac.xml"
export ECJ_EFFECTIVE_POM=""
effective_pom() {
  local effective_args rc=0
  effective_args=$(grep -oE '(^| )(-(P|D)[^ ]+|(-f|--file) [^ ]+)' <<<"$CMD" | tr '\n' ' ')
  touch "$DIR.effective-start"
  MAVEN_OPTS="${MAVEN_OPTS:-} -Xmx3g" timeout 300 mvn -B -q $REPO_ARGS $effective_args -Dsort.skip=true -Dgib.disable=true -Dgib.enabled=false -Daether.connector.http.retryHandler.count=6 -Daether.connector.http.retryHandler.interval=15000 -Daether.connector.http.retryHandler.serviceUnavailable=429,503 help:effective-pom -Doutput="$1" >>"$LOG" 2>&1 || rc=1
  find "$HOME/.m2/repository" -newer "$DIR.effective-start" \( -name '*.lastUpdated' -o -name 'resolver-status.properties' \) -delete 2>/dev/null
  rm -f "$DIR.effective-start"
  return $rc
}
ORIGINAL_PROC_SET=0
if { [ "$ECJ_VERSION" = javac ] || [ "$ECJ_VERSION" = merapi ]; } && [ -f pom.xml ] \
    && { grep -qE -e '<proc>|maven\.compiler\.proc|-proc:' <<<"$CMD" \
    || grep -rqE --include='pom*.xml' --exclude-dir=src --exclude-dir=target -e '<proc>|maven\.compiler\.proc|-proc:' .; }; then
  ORIGINAL_PROC_SET=1
fi
if [ "$ECJ_VERSION" = merapi ]; then
  if [ -f pom.xml ] && effective_pom "$DIR.effective-pom.xml"; then
    ECJ_EFFECTIVE_POM="$DIR.effective-pom.xml"
  fi
  find . -name 'pom*.xml' -not -path '*/src/*' -not -path '*/target/*' | while read -r pom; do
    python3 "$ROOT/scripts/enable-ecj-maven.py" "$pom" merapi >>"$LOG" 2>&1
  done
  if [ -n "$(find . -maxdepth 1 \( -name 'build.gradle*' -o -name 'settings.gradle*' \) -print -quit)" ]; then
    MERAPI_INIT_SCRIPT="${GRADLE_USER_HOME:-$HOME/.gradle}/init.d/merapi.init.gradle.kts"
    mkdir -p "$(dirname "$MERAPI_INIT_SCRIPT")"
    cp "$ROOT/settings/merapi.init.gradle.kts" "$MERAPI_INIT_SCRIPT.$$"
    mv -f "$MERAPI_INIT_SCRIPT.$$" "$MERAPI_INIT_SCRIPT"
  fi
elif [ "$ECJ_VERSION" = javac ]; then
  if [ -f pom.xml ]; then
    if effective_pom "$DIR.effective-pom.xml"; then
      ECJ_EFFECTIVE_POM="$DIR.effective-pom.xml"
    else
      echo "== effective pom failed: the compiler plugins inherited from remote parents keep ECJ" >>"$LOG"
      if grep -rqE --include='pom*.xml' --exclude-dir=src --exclude-dir=target '<(compilerId|maven\.compiler\.compilerId)>\s*(eclipse|jdt|\$\{)' .; then
        export ECJ_NATIVE_BUILD=1
      fi
    fi
  fi
  find . -name 'pom*.xml' -not -path '*/src/*' -not -path '*/target/*' | while read -r pom; do
    python3 "$ROOT/scripts/enable-ecj-maven.py" "$pom" javac >>"$LOG" 2>&1
  done
  if [ -n "$ECJ_EFFECTIVE_POM" ] && [ -n "$(python3 "$ROOT/scripts/enable-ecj-maven.py" "$ECJ_EFFECTIVE_POM" ecj-modules 2>>"$LOG")" ] \
      && effective_pom "$DIR.effective-pom-javac.xml"; then
    STILL_ECJ="$(python3 "$ROOT/scripts/enable-ecj-maven.py" "$DIR.effective-pom-javac.xml" ecj-modules 2>>"$LOG" | tr '\n' ' ')"
    [ -z "$STILL_ECJ" ] || echo "== the effective pom still compiles with ECJ after the rewrite: $STILL_ECJ" >>"$LOG"
  fi
elif ! { [ -n "$PATCH" ] && [ -f "$ROOT/patches/$PATCH" ]; } && [ -f pom.xml ]; then
  if effective_pom "$DIR.effective-pom.xml"; then
    ECJ_EFFECTIVE_POM="$DIR.effective-pom.xml"
  else
    echo "== effective pom failed: the compiler arguments of remote parents are not cleaned" >>"$LOG"
  fi
  # every pom: the modules do not always inherit from the root pom
  find . -name 'pom*.xml' -not -path '*/src/*' -not -path '*/target/*' | while read -r pom; do
    python3 "$ROOT/scripts/enable-ecj-maven.py" "$pom" "$ECJ_VERSION" >>"$LOG" 2>&1
  done
fi

# Java Flight Recorder: ECJ runs inside the Maven JVM (and inside the java process of the JDK project).
# JFR_FILE is the recording to write. It collects as much as possible: the `profile` settings with a CPU sample every
# JFR_CPU_PERIOD (default 5 ms, instead of 10 ms), up to JFR_ALLOC_THROTTLE allocation samples (default 1000/s, instead
# of 300/s), stacks up to JFR_STACK_DEPTH frames (default 2048, instead of 64: the ECJ stacks are deep and a truncated
# stack loses the callers), a 1 ms threshold for I/O, locks, parks and JIT compilations, a 10 ms native sample and
# the old object samples (their path to the GC roots, JFR_GC_ROOTS=path-to-gc-roots=true, walks the whole heap when the JVM
# exits: off by default, it can be slow on the multi-GB builds). The size is capped by JFR_MAX_SIZE.
if [ -n "${JFR_FILE:-}" ]; then
  mkdir -p "$(dirname "$JFR_FILE")"
  JFR_EVENTS="jdk.ExecutionSample#period=${JFR_CPU_PERIOD:-5ms},jdk.NativeMethodSample#period=10ms"
  JFR_EVENTS="$JFR_EVENTS,jdk.ObjectAllocationSample#throttle=${JFR_ALLOC_THROTTLE:-1000/s}"
  JFR_EVENTS="$JFR_EVENTS,jdk.FileRead#threshold=1ms,jdk.FileWrite#threshold=1ms,jdk.SocketRead#threshold=1ms,jdk.SocketWrite#threshold=1ms"
  JFR_EVENTS="$JFR_EVENTS,jdk.JavaMonitorEnter#threshold=1ms,jdk.JavaMonitorWait#threshold=1ms,jdk.ThreadPark#threshold=1ms"
  JFR_EVENTS="$JFR_EVENTS,jdk.Compilation#threshold=1ms,jdk.OldObjectSample#cutoff=infinity"
  export JFR_OPTS="-XX:FlightRecorderOptions:stackdepth=${JFR_STACK_DEPTH:-2048},memorysize=256m -XX:StartFlightRecording=filename=$JFR_FILE,settings=profile,$JFR_EVENTS,${JFR_GC_ROOTS:-path-to-gc-roots=false},dumponexit=true,maxsize=${JFR_MAX_SIZE:-300M}"
  export MAVEN_OPTS="${MAVEN_OPTS:-} $JFR_OPTS"
fi
# The same heap and collector for every label and every project: the defaults (a quarter of the RAM, SerialGC on a
# runner with fewer than 2 CPUs) differ between machines. compile-jdk.sh uses the same HEAP_OPTS.
export HEAP_OPTS="${HEAP_OPTS:--Xms4g -Xmx4g -XX:+UseG1GC}"
export MAVEN_OPTS="${MAVEN_OPTS:-} $HEAP_OPTS -Xss4m -Dgrape.config=$ROOT/settings/grapeConfig.xml"
SAMPLY_MAVEN=""
if [ "$ECJ_VERSION" = merapi ] && [ "$MERAPI_MODE" != fork ]; then
  export MAVEN_OPTS="$MAVEN_OPTS --enable-native-access=ALL-UNNAMED"
  if [ -n "$SAMPLY_PREFIX" ] && grep -qE '(^|[ /;&(])mvnw?( |$)' <<<"$CMD"; then
    SAMPLY_MAVEN="$SAMPLY_DIR/$NAME/maven.json.gz"
    # the perf map only exists on Linux
    [ "$PLATFORM_OS" != linux ] || export MAVEN_OPTS="$MAVEN_OPTS -XX:+UnlockDiagnosticVMOptions -XX:+DumpPerfMapAtExit"
  fi
fi
# On Windows the whole build of every project, also of those that fork Merapi (Gradle, the JDK, the mode fork): samply
# records the system there, one recording at a time
if [ "$ECJ_VERSION" = merapi ] && [ "$PLATFORM_OS" = windows ] && [ -n "$SAMPLY_PREFIX" ]; then
  SAMPLY_MAVEN="$SAMPLY_DIR/$NAME/maven.json.gz"
fi
# Lombok generates its members in javac through an annotation processor, but in ECJ only through its Java agent, which
# patches the compiler in the JVM that runs it (Maven's, plexus-compiler-eclipse compiles in process). Without it a
# Lombok project fails with ECJ for no reason of the compiler (getters, builders, log fields and constructors missing).
# One pinned version of the agent for every project: it handles the annotations of the older versions too.
# Limits: a compiler forked in another JVM does not get the agent, and the agent adds a little to the measured time of
# the ECJ builds.
if [ -n "$LOMBOK" ]; then
  if [ -n "$LOMBOK_JAR" ]; then
    [ -z "$CP_AGENT" ] || export MAVEN_OPTS="$MAVEN_OPTS -javaagent:$CP_AGENT=$ECJ_JAR"
    export MAVEN_OPTS="$MAVEN_OPTS -javaagent:$LOMBOK_JAR=ECJ"
    echo "== Lombok agent $(basename "$LOMBOK_JAR" .jar | sed "s/^lombok-//") for ECJ" >>"$LOG"
  else
    echo "== Lombok agent: download failed" >>"$LOG"
  fi
fi
if [ -s "$ECJ_JVM_ARGS_FILE" ]; then
  JVM_ARGS=""
  while IFS= read -r option; do
    if "${JAVA_HOME:+$JAVA_HOME/bin/}java" "$option" -version >/dev/null 2>&1; then
      JVM_ARGS="$JVM_ARGS $option"
    else
      echo "== JVM option of the compiler arguments that this JDK refuses, dropped: $option" >>"$LOG"
    fi
  done < <(tr -d '\r' < "$ECJ_JVM_ARGS_FILE" | sort -u)
  if [ -n "$JVM_ARGS" ]; then
    export MAVEN_OPTS="$MAVEN_OPTS$JVM_ARGS"
    echo "== JVM options of the compiler arguments:$JVM_ARGS" >>"$LOG"
  fi
fi
BASE_MAVEN_OPTS="$MAVEN_OPTS"
# Maven (3.9 and later) reads these arguments from the environment: time stamps on every log line give the time spent
# in the compiler plugin alone.
BASE_MAVEN_ARGS="-Dorg.slf4j.simpleLogger.showDateTime=true -Dorg.slf4j.simpleLogger.dateTimeFormat=HH:mm:ss.SSS"
# sortpom verifies that the poms are sorted: the compiler plugin that enable-ecj-maven.py adds is not (Ranger, Slice,
# Aircompressor, Spring Data Neo4j). Skipped for every label, so that javac and ECJ build in the same conditions.
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Dsort.skip=true"
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Daether.connector.http.retryHandler.count=6 -Daether.connector.http.retryHandler.interval=15000 -Daether.connector.http.retryHandler.intervalMax=60000 -Daether.connector.http.retryHandler.serviceUnavailable=429,503"
# editorconfig-maven-plugin checks the formatting of every file, the poms that enable-ecj-maven.py rewrote too (Stormcrawler)
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Deditorconfig.skip=true"
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Dformatter.skip=true -Dspring-javaformat.skip=true"
# pgpverify-maven-plugin asks a key server for the signature of every dependency: a key server that answers 404 failed
# Dropwizard, with javac too (nothing to do with the compiler)
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Dpgpverify.skip=true"
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Dgib.disable=true -Dgib.enabled=false"
if { [ "$ECJ_VERSION" = javac ] || { [ "$ECJ_VERSION" = merapi ] && [ -n "$ECJ_EFFECTIVE_POM" ] && python3 "$ROOT/scripts/enable-ecj-maven.py" "$ECJ_EFFECTIVE_POM" compiler-supports-proc >/dev/null 2>&1; }; } && [ -f pom.xml ] \
    && [ "$("${JAVA_HOME:+$JAVA_HOME/bin/}java" -XshowSettings:properties -version 2>&1 | sed -n 's/^ *java\.specification\.version = //p' | tr -d '\r')" -ge 23 ] 2>/dev/null \
    && [ "$ORIGINAL_PROC_SET" = 0 ] \
    && ! grep -qsE -e '<proc>|maven\.compiler\.proc|-proc:' "${ECJ_EFFECTIVE_POM:-/dev/null}"; then
  BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Dmaven.compiler.proc=full"
  echo "== $ECJ_VERSION runs the annotation processors of the class path, as ECJ does: -Dmaven.compiler.proc=full" >>"$LOG"
fi
BASE_MAVEN_ARGS="$BASE_MAVEN_ARGS -Daether.dependencyCollector.impl=bf -Daether.dependencyCollector.bf.threads=3 -Daether.checksums.algorithms=SHA-1 -Daether.layout.maven2.checksumAlgorithms=SHA-1"
BUILD_SKIPS="-Dasciidoctor.skip=true -Dmaven.gitcommitid.skip=true"
[ "$(field no_build_skips)" != true ] || BUILD_SKIPS=""
RUNS="$ROOT/work/$NAME-$LABEL-runs"   # the directory of the measured build (1): time, GC logs, Maven log, produced classes
rm -rf "$RUNS"; mkdir -p "$RUNS"
echo "== $NAME with ECJ $ECJ_VERSION ($LABEL): $CMD" | tee -a "$LOG"

# the class files that a build writes (see also clean_build)
CLASS_FILES=( \( -path '*/target/classes/*' -o -path '*/target/test-classes/*' -o -path '*/build/classes/*' -o -path './out-java.*' \) -name '*.class' )

clean_build() {
  # drop the compiled classes so that the next build compiles everything again
  find . -type d \( -path '*/target/classes' -o -path '*/target/test-classes' -o -path '*/build/classes' -o -path './out-java.*' -o -path '*/target/generated-sources/annotations' -o -path '*/target/generated-test-sources/test-annotations' \) -prune -exec rm -rf {} + 2>/dev/null
}

# The log with the paths of $DIR as the shell writes them: on Windows, the compilers print D:\a\b and Maven /D:/a/b
plain_log() {
  if [ "$PLATFORM_OS" = windows ]; then
    tr -d '\r' < "$LOG" | sed -E 's#\\#/#g; s#(^|[ (])/([A-Za-z]:/)#\1\2#g'
  else
    cat "$LOG"
  fi
}

# Elapsed seconds, user and system CPU seconds and peak resident set size (KB) of the whole process tree.
# $1 = number of the run. The result is the exit code of the build.
measured_build() {
  local rd="$RUNS/$1"
  rm -rf "$rd"; mkdir -p "$rd"
  export MAVEN_OPTS="$BASE_MAVEN_OPTS"
  # gc: every pause; gc+cpu: the CPU time of the GC threads of every pause
  export GC_OPTS="-Xlog:gc,gc+cpu:file=$rd/gc-%p.log:uptime:filecount=0"
  export MAVEN_OPTS="$MAVEN_OPTS $GC_OPTS"
  export MAVEN_ARGS="$BASE_MAVEN_ARGS $BUILD_SKIPS $MIRROR_ARGS"
  export MAVEN_CONFIG="$MAVEN_ARGS"
  # a build that hangs (HummerRisk waited 3.5 hours for nothing) must not hold the whole job: the longest build, NiFi
  # with javac, takes about 75 minutes. It exits with 124, or 137 when the build ignored SIGTERM and was killed
  local rc=0 profiled=""
  if [ -n "$SAMPLY_MAVEN" ] && [ "$PLATFORM_OS" != linux ]; then
    printf '%s\n' "$CMD" > "$rd/command.sh"
    if [ "$PLATFORM_OS" = macos ]; then
      # only the java of Maven gets the library of samply (samply-record.sh), with one that takes it out of its
      # environment: macOS kills its own programs (/bin/sh) when java starts them with it
      echo '#include <stdlib.h>
        __attribute__((constructor)) static void clean(void) { unsetenv("DYLD_INSERT_LIBRARIES"); }' > "$rd/clean.c"
      clang -dynamiclib -o "$rd/clean.dylib" "$rd/clean.c" >>"$LOG" 2>&1 || echo "== no clang: no profile of the java of Maven" >>"$LOG"
      # mvn always runs $JAVA_HOME/bin/java: a JAVA_HOME of links, whose java is a script
      local java_home
      java_home="$(realpath "$rd")/jdk"
      mkdir -p "$java_home/bin"
      for entry in "$JDK_HOME"/*; do [ "${entry##*/}" = bin ] || ln -s "$entry" "$java_home/"; done
      for entry in "$JDK_HOME"/bin/*; do [ "${entry##*/}" = java ] || ln -s "$entry" "$java_home/bin/"; done
      {
        echo '#!/bin/sh'
        printf '[ -z "$SAMPLY_DYLD" ] || [ ! -f %q ] || export DYLD_INSERT_LIBRARIES="$SAMPLY_DYLD":%q\n' "$(realpath "$rd")/clean.dylib" "$(realpath "$rd")/clean.dylib"
        printf 'exec %q "$@"\n' "$JDK_HOME/bin/java"
      } > "$java_home/bin/java"
      chmod +x "$java_home/bin/java"
      printf 'export JAVA_HOME=%q\n%s\n' "$java_home" "$CMD" > "$rd/command.sh"
    fi
    SAMPLY_ONLY_JAVA=1 SAMPLY_RATE="${SAMPLY_MAVEN_RATE:-250}" bash "$ROOT/scripts/samply-record.sh" "$SAMPLY_MAVEN" \
      python3 "$ROOT/scripts/measure.py" "$rd/time" timeout -k 60 "${BUILD_TIMEOUT:-5400}" bash "$rd/command.sh" >"$rd/run.log" 2>&1 9>&-
    rc=$?
    profiled=1
  elif [ -n "$SAMPLY_MAVEN" ]; then
    /usr/bin/time -f '%e %U %S %M' -o "$rd/time.samply" timeout -k 60 "${BUILD_TIMEOUT:-5400}" \
      env SAMPLY_RATE="${SAMPLY_MAVEN_RATE:-250}" bash "$ROOT/scripts/samply-record.sh" "$SAMPLY_MAVEN" \
      /usr/bin/time -f '%e %U %S %M' -o "$rd/time" bash -c "$CMD" >"$rd/run.log" 2>&1 9>&-
    rc=$?
    profiled=1
    [ -s "$rd/time" ] || mv -f "$rd/time.samply" "$rd/time"
    rm -f "$rd/time.samply"
  fi
  if [ -n "$profiled" ]; then
    if [ -e "$SAMPLY_MAVEN.notstarted" ]; then
      echo "== samply could not start the build: built without profile (see $SAMPLY_MAVEN.log)" >>"$LOG"
      profiled=""
    elif [ -e "$SAMPLY_MAVEN.stopped" ] && [ -z "$NO_REBUILD" ]; then
      echo "== samply stopped during the build: built again without profile (see $SAMPLY_MAVEN.log)" >>"$LOG"
      clean_build
      rm -f "$rd"/gc-*.log
      [ -z "$MERAPI_INVOCATIONS" ] || : > "$MERAPI_INVOCATIONS"
      profiled=""
    elif [ -e "$SAMPLY_MAVEN.stopped" ]; then
      echo "== samply stopped during the build, which cannot be built again (no_rebuild): no result of the compiler" >>"$LOG"
    fi
    rm -f "$SAMPLY_MAVEN.notstarted" "$SAMPLY_MAVEN.stopped"
  fi
  if [ -z "$profiled" ]; then
    export MAVEN_OPTS="${MAVEN_OPTS// -XX:+UnlockDiagnosticVMOptions -XX:+DumpPerfMapAtExit/}"
    if [ "$PLATFORM_OS" = linux ]; then
      /usr/bin/time -f '%e %U %S %M' -o "$rd/time" timeout -k 60 "${BUILD_TIMEOUT:-5400}" bash -c "$CMD" >"$rd/run.log" 2>&1 9>&-
    else
      # the command in a file: its quotes do not survive the way through a native program on Windows
      printf '%s\n' "$CMD" > "$rd/command.sh"
      python3 "$ROOT/scripts/measure.py" "$rd/time" timeout -k 60 "${BUILD_TIMEOUT:-5400}" bash "$rd/command.sh" >"$rd/run.log" 2>&1 9>&-
    fi
    rc=$?
  fi
  [ -z "$SAMPLY_MAVEN" ] || [ -n "${SHARED_RUNNER:-}" ] || find /tmp -maxdepth 1 -name 'perf-*.map' -newer "$DIR.attempt-start" -delete 2>/dev/null
  cat "$rd/run.log" >>"$LOG"
  # the work done: number and size of the class files (ECJ does not print the number of source files it compiles)
  find . "${CLASS_FILES[@]}" -printf '%s\n' \
    | awk '{n++; b+=$1} END{print n+0, b+0}' > "$rd/classes"
  if [ "$(field ecj_no_class_files)" = true ] && [ "$ECJ_VERSION" != javac ] && [ "$ECJ_VERSION" != merapi ]; then
    rm -f "$rd/classes"
  fi
  return $rc
}

# One build, online: there is no warm-up build (it doubled the cost of every project). The wall time includes the
# download of the dependencies that are not in ~/.m2 (see cache_m2 in projects.json); the compile time, taken from the
# time stamps of the compiler plugin, does not.
# A download that fails (Maven Central answers 502, a timeout...) is not a failure of the compiler: try again, up to 3
# times, from scratch (the classes of the failed attempt are deleted, so that the measured build compiles everything).
# Not when the build has compile errors (it is a result), nor for a project whose reactor plugin is built by the build
# itself (Avro, no_rebuild in projects.json: it cannot run again after its classes were deleted).
TRANSIENT_ERRORS='status code:? (429|5[0-9][0-9])|Could not acquire (read |write )?lock|Connection reset|[Cc]onnect(ion)? timed out|[Rr]ead timed out|Premature end of Content-Length'
STATUS=0
for attempt in 1 2 3; do
  MIRROR_ARGS="$REPO_ARGS"
  echo "== build, attempt $attempt (Google mirror, then Maven Central)" >>"$LOG"
  touch "$DIR.attempt-start"
  [ -z "$MERAPI_INVOCATIONS" ] || : > "$MERAPI_INVOCATIONS"
  measured_build 1
  STATUS=$?
  if [ "$STATUS" != 0 ] && [ "$attempt" -lt 3 ] && [ -z "$NO_REBUILD" ] && [ -f "$GRADLE_MIRROR_SCRIPT" ] \
      && grep -q "^Initialization script '.*/mirror\.init\.gradle\.kts'" "$RUNS/1/run.log"; then
    echo "== the Gradle init script of the Google mirror failed: built again without it" >>"$LOG"
    rm -f "$GRADLE_MIRROR_SCRIPT"
    clean_build
    continue
  fi
  [ "$STATUS" != 0 ] && [ "$STATUS" != 124 ] && [ "$STATUS" != 137 ] && [ "$attempt" -lt 3 ] && [ -z "$NO_REBUILD" ] \
    && grep -q -E -e "$TRANSIENT_ERRORS" -e 'Could not transfer artifact|Failed to read artifact descriptor|Unresolveable build extension|Could not resolve host|Could not resolve all (artifacts|dependencies|files)|Could not find artifact|was cached in the local repository|Error grabbing Grapes|Failed to fetch https?://|Can.t get https?://|curl: \(([67]|18|22|28|35|56)\)' "$RUNS/1/run.log" \
    && ! grep -q -E 'COMPILATION ERROR|^[0-9]+\. ERROR in |\[ERROR\] .*\.java:\[[0-9]+,[0-9]+\]|\.java:[0-9]+: error:' "$RUNS/1/run.log" || break
  echo "== build failed on a network error" >>"$LOG"
  find "$HOME/.m2/repository" -newer "$DIR.attempt-start" \( -name '*.lastUpdated' -o -name 'resolver-status.properties' \) -delete 2>/dev/null
  sleep $((60 + RANDOM % 60))
  clean_build
done
if [ "$STATUS" = 0 ]; then
  echo "success" > "$ROOT/results/$NAME-$LABEL.status"
elif [ "$STATUS" != 124 ] && [ "$STATUS" != 137 ] \
    && grep -E '^([0-9:.]+ )?\[ERROR\]|^ *> ' "$RUNS/1/run.log" | grep -q -E "$TRANSIENT_ERRORS" \
    && ! grep -q -E 'COMPILATION ERROR|Compilation failure|Compilation failed|^[0-9]+\. ERROR in |\[ERROR\] .*\.java:\[[0-9]+,[0-9]+\]|\.java:[0-9]+: error:|Fatal error compiling|internal compiler error|Unknown source: java\.lang\.' "$RUNS/1/run.log" \
    && [ -z "$(grep -E '^([0-9:.]+ )?\[ERROR\] Failed to execute goal' "$RUNS/1/run.log" | grep -v -E 'Failed to execute goal on project [^:]+: Could not (resolve|collect) dependencies|Execution [^ ]+ of goal [^ ]+ failed: Plugin .* or one of its dependencies could not be resolved')" ] \
    && [ -z "$(grep -E '^([0-9:.]+ )?\[ERROR\]|^ *> ' "$RUNS/1/run.log" | grep -E 'status code:? 4([01][0-9]|2[0-8]|[3-9][0-9])|Could not find artifact|> Could not find |Failure to find|was cached in the local repository|was not found in .* during a previous attempt|maven-default-http-blocker|Could not resolve host|Unknown ?[Hh]ost|Name or service not known|Temporary failure in name resolution|Connection refused')" ] \
    && [ "$(awk -v transient="$TRANSIENT_ERRORS" '
        function close_block() { if (open && !(block ~ /Could not resolve/ && block ~ transient)) failed++; open = 0; block = "" }
        /^\* What went wrong:/ { close_block(); open = 1; next }
        /^\* (Try|Exception is):/ || /^BUILD FAILED/ || /^[0-9]+: Task failed with an exception/ { close_block(); next }
        open { block = block "\n" $0 }
        END { close_block(); print failed + 0 }' "$RUNS/1/run.log")" = 0 ]; then
  if [ -n "$NO_REBUILD" ]; then
    echo "== build failed on a download error in its only attempt (no_rebuild): no result of the compiler" >>"$LOG"
  else
    echo "== build failed on a download error in its last attempt ($attempt of 3): no result of the compiler" >>"$LOG"
  fi
  echo "download failed" > "$ROOT/results/$NAME-$LABEL.status"
elif [ "$STATUS" = 124 ] || [ "$STATUS" = 137 ]; then
  # 137 is also a build that the kernel killed for lack of memory
  echo "== build killed (exit $STATUS: stopped after ${BUILD_TIMEOUT:-5400} seconds, or out of memory)" >>"$LOG"
  echo "build failed" > "$ROOT/results/$NAME-$LABEL.status"
else
  echo "build failed" > "$ROOT/results/$NAME-$LABEL.status"
fi

# A build that prints compiler errors and still exits 0 (a pom with <failOnError>false</failOnError>) is not a real
# build: it did not compile the project. The plugins that run javac for themselves (delombok, annotation processing)
# also print errors without failing the build: for javac only the diagnostics of the Maven compiler plugin,
# '[ERROR] /path/File.java:[line,col]', count here; for ECJ its own 'N. ERROR in ...' lines are the compiler's.
if [ "$STATUS" = 0 ]; then
  SILENT_COMPILE_ERRORS=0
  if [ "$ECJ_VERSION" = javac ] || [ "$ECJ_VERSION" = merapi ]; then
    grep -qE "^([0-9:.]+ )?\[ERROR\] $DIR/?[^:]*\.java:\[[0-9]+,[0-9]+\]" <(plain_log) && SILENT_COMPILE_ERRORS=1
  else
    grep -qE '^[0-9]+\. ERROR in ' "$LOG" && SILENT_COMPILE_ERRORS=1
  fi
  if [ "$SILENT_COMPILE_ERRORS" = 1 ]; then
    echo "== the compiler reported errors although the build exited 0: not a successful build (a pom with failOnError=false?)" >>"$LOG"
    echo "build failed" > "$ROOT/results/$NAME-$LABEL.status"
    STATUS=1
  fi
fi

# A Maven build that never says it compiled with ECJ was silently built with javac and would prove nothing.
if [ "$ECJ_VERSION" != javac ] && [ "$ECJ_VERSION" != merapi ] && [ -z "$PATCH" ] && [ -f "$DIR/${SUBDIR:-.}/pom.xml" ] && ! grep -q "Compiling with eclipse" "$LOG" \
    && [ "$(cat "$ROOT/results/$NAME-$LABEL.status")" != "download failed" ]; then
  echo "ecj not used" > "$ROOT/results/$NAME-$LABEL.status"
fi
if [ "$ECJ_VERSION" = javac ] && [ -f "$DIR/${SUBDIR:-.}/pom.xml" ] && grep -q "Compiling with eclipse" "$LOG" \
    && [ "$(cat "$ROOT/results/$NAME-$LABEL.status")" != "download failed" ]; then
  echo "javac not used" > "$ROOT/results/$NAME-$LABEL.status"
fi
if [ "$ECJ_VERSION" = merapi ]; then
  MERAPI_FORKED="$(grep -s -c -v -x -e '-version' -e '-fullversion' "$MERAPI_INVOCATIONS" || true)"
  MERAPI_IN_PROCESS="$(grep -s -E 'Compiling [0-9]+ source files? with merapi \[' "$RUNS/1/run.log" | grep -v -c -E 'with merapi \[forked' || true)"
  MERAPI_RUNS=$(( ${MERAPI_FORKED:-0} + ${MERAPI_IN_PROCESS:-0} ))
  echo "== Merapi compiled $MERAPI_RUNS times: ${MERAPI_IN_PROCESS:-0} in the Maven JVM, ${MERAPI_FORKED:-0} in forked processes" >>"$LOG"
  JAVAC_IN_MERAPI_BUILD="$(grep -s -c -E 'Compiling [0-9]+ source files? with javac \[' "$RUNS/1/run.log" || true)"
  [ "$MERAPI_MODE" = fork ] || [ "${JAVAC_IN_MERAPI_BUILD:-0}" = 0 ] || echo "== ${JAVAC_IN_MERAPI_BUILD} compile tasks used javac instead of Merapi" >>"$LOG"
  MERAPI_SKIPPED="$(grep -c '^merapi skipped ' "$LOG" || true)"
  [ "${MERAPI_SKIPPED:-0}" = 0 ] || echo "== Merapi skipped ${MERAPI_SKIPPED} compile tasks, whose toolchain is another JDK" >>"$LOG"
  sed 's/^/== merapi /' "$MERAPI_INVOCATIONS" >>"$LOG" 2>/dev/null
  if [ -n "$SAMPLY_PREFIX" ]; then
    SAMPLY_PROFILES="$(find "$SAMPLY_DIR/$NAME" -name '*.json.gz' | wc -l)"
    echo "== samply recorded $SAMPLY_PROFILES profiles of Merapi in $SAMPLY_DIR/$NAME" >>"$LOG"
    [ "$SAMPLY_PROFILES" = 0 ] || PROFILER=samply
    for samply_log in "$SAMPLY_DIR/$NAME"/*.log; do
      [ -f "$samply_log" ] || continue
      sed "s#^#== samply $(basename "$samply_log" .json.gz.log): #" "$samply_log" >>"$LOG"
      rm -f "$samply_log"
    done
    rmdir "$SAMPLY_DIR/$NAME" 2>/dev/null
  fi
  if [ "${MERAPI_RUNS:-0}" = 0 ] && [ "$(cat "$ROOT/results/$NAME-$LABEL.status")" != "download failed" ]; then
    echo "merapi not used" > "$ROOT/results/$NAME-$LABEL.status"
  fi
fi

# One normalized line per compile error: "<path relative to the project>:<line> <message>".
# Maven prints "[ERROR] /path/File.java:[12,5] message", ECJ itself prints "ERROR in /path/File.java (at line 12)".
# A successful build has no compile error: the diagnostics that other plugins print (delombok, annotation processing:
# Spring Data MongoDB, Dnsjava) are not compile errors of the build and are not reported (a silent compiler failure
# was turned into a failed build above).
if [ "$STATUS" = 0 ]; then
  : > "$ROOT/results/$NAME-$LABEL.errors"
else
  {
    sed -n -E "s#^([0-9:.]+ )?\[ERROR\] $DIR/?([^:]*\.java):\[([0-9]+),[0-9]+\] (.*)#\2:\3 \4#p" <(plain_log)
    sed -n -E "s#^$DIR/?([^:]*\.java):([0-9]+): error: (.*)#\1:\2 \3#p" <(plain_log)
    awk -v d="$DIR/" '/^[0-9]+\. ERROR in /{sub(d,""); f=$4; l=$7; sub(/\)/,"",l); getline; getline; getline; print f ":" l " " $0}' <(plain_log)
  } | sort -u > "$ROOT/results/$NAME-$LABEL.errors"
fi
PROFILER="${PROFILER:-}" python3 "$ROOT/scripts/metrics.py" 0 0 "$RUNS"/* > "$ROOT/results/$NAME-$LABEL.metrics" 2>>"$LOG" || true

# The class files, when the run compares those of the baseline and head builds (bytecode input of the workflow): one line
# per class file compiled from Java sources, "<path relative to the build directory> <the first 16 hex digits of its
# SHA-256>", sorted (scripts/class-digests.py; a few seconds for the largest projects). The second build of a project
# whose class files differ (confirm jobs) also keeps the class files listed in $KEEP_CLASSES_LISTS/<project>.txt, for the
# javap diff of scripts/bytecode.py.
if [ -n "${CLASS_DIGESTS:-}" ] && [ "$ECJ_VERSION" != javac ]; then
  # no list at all when it fails: the project is not compared, rather than compared with an empty list
  python3 "$ROOT/scripts/class-digests.py" . > "$ROOT/results/$NAME-$LABEL.classes" 2>>"$LOG" \
    || rm -f "$ROOT/results/$NAME-$LABEL.classes"
  if [ -n "${KEEP_CLASSES_LISTS:-}" ] && [ -f "$KEEP_CLASSES_LISTS/$NAME.txt" ]; then
    while IFS= read -r f; do
      [ -f "$f" ] || continue
      mkdir -p "$ROOT/classes/$NAME-$LABEL/$(dirname "$f")"
      cp "$f" "$ROOT/classes/$NAME-$LABEL/$f"
    done < "$KEEP_CLASSES_LISTS/$NAME.txt"
  fi
fi
# The test suite (test in projects.json), in the second builds of a project whose class files differ (RUN_TESTS, the
# confirm jobs of a run with the bytecode input): the class files of the two compilers are not the same, the tests tell
# whether they still behave the same (scripts/tests-compare.py). Only there: the tests cost time, and they say nothing
# new when the class files are identical. The command runs in the tree of the build; for Maven, its compiler plugin
# finds the classes up to date, and what it compiles again is compiled with the same ECJ (the poms are still rewritten).
# A test that fails is run once more (surefire and failsafe rerunFailingTestsCount): a flaky test is not a
# difference of the compilers. "<project>-<label>.tests" holds the summary of scripts/test-results.py.
TEST_CMD="$(field test)"
# RUN_TESTS=all: every build runs its tests (the calibration of new test commands, tests input of the workflow).
if [ -n "${RUN_TESTS:-}" ] && [ -n "$TEST_CMD" ] \
    && { [ "$RUN_TESTS" = all ] || { [ -n "${KEEP_CLASSES_LISTS:-}" ] && [ -f "$KEEP_CLASSES_LISTS/$NAME.txt" ]; }; } \
    && [ "$(cat "$ROOT/results/$NAME-$LABEL.status")" = success ]; then
  echo "== tests: $TEST_CMD" | tee -a "$LOG"
  TEST_START=$SECONDS
  MAVEN_OPTS="$BASE_MAVEN_OPTS" MAVEN_ARGS="$BASE_MAVEN_ARGS $REPO_ARGS -Dsurefire.rerunFailingTestsCount=1 -Dfailsafe.rerunFailingTestsCount=1" \
    MAVEN_CONFIG="$BASE_MAVEN_ARGS $REPO_ARGS -Dsurefire.rerunFailingTestsCount=1 -Dfailsafe.rerunFailingTestsCount=1" \
    timeout -k 60 "${TEST_TIMEOUT:-1800}" bash -c "$TEST_CMD" >>"$LOG" 2>&1 9>&-
  TEST_STATUS=$?
  python3 "$ROOT/scripts/test-results.py" . "$TEST_STATUS" "$((SECONDS - TEST_START))" > "$ROOT/results/$NAME-$LABEL.tests" 2>>"$LOG" \
    || rm -f "$ROOT/results/$NAME-$LABEL.tests"
  echo "tests: $(head -1 "$ROOT/results/$NAME-$LABEL.tests" 2>/dev/null)" | tee -a "$LOG"
fi
rm -rf "$RUNS"
echo "$(wc -l < "$ROOT/results/$NAME-$LABEL.errors") compile errors, status $(cat "$ROOT/results/$NAME-$LABEL.status")"
