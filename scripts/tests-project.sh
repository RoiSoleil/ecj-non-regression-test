#!/usr/bin/env bash
set -uo pipefail
NAME="$1"
ROOT="$(pwd)"
CONFIG="${PROJECTS_FILE:-$ROOT/projects.json}"
OUT="$ROOT/out/$NAME"
WORK="$ROOT/work"
SOURCE="$WORK/$NAME.source"
DIR="$WORK/$NAME"
RUN="$WORK/$NAME.run"
SIDE_TIMEOUT="${SIDE_TIMEOUT:-2400}"
TOTAL_TIME="${TOTAL_TIME:-18000}"
LOCAL_REPOSITORY="${M2_REPO:-$HOME/.m2/repository}"
export JAVA_HOME="${JAVA_HOME:-$(dirname "$(dirname "$(realpath "$(command -v java)")")")}"
export ROOT TZ=UTC LANG=C.UTF-8 LC_ALL=C.UTF-8
unset GITHUB_ENV GITHUB_PATH GITHUB_OUTPUT GITHUB_STATE GITHUB_STEP_SUMMARY

field() { jq -r --arg n "$NAME" ".[] | select(.name==\$n) | .$1 // empty" "$CONFIG"; }
CMD="$(field cmd)"
SUBDIR="$(field dir)"
PRE="$(field pre)"

mkdir -p "$OUT" "$WORK" "$LOCAL_REPOSITORY"
rm -rf "$SOURCE" "$DIR" "$RUN" "$OUT"/*
LOG="$OUT/prepare.log"
: > "$LOG"
trap 'cd "$ROOT"; rm -rf "$SOURCE" "$DIR" "$RUN" "$WORK/$NAME.jdk" "$WORK/$NAME.jvm-args" "$WORK/$NAME.effective-pom.xml" "$WORK/$NAME.installed"' EXIT

stop() {
  echo "$1" > "$OUT/status"
  python3 -I "$ROOT/scripts/tests-verdict.py" write "$OUT"
  echo "$NAME: excluded, $1"
  exit 0
}

if [ -n "${CI:-}" ]; then
  printf '<toolchains>\n' > "$HOME/.m2/toolchains.xml"
  for version in 8 11 17 21 25 26 27; do
    echo "<toolchain><type>jdk</type><provides><version>$version</version><vendor>temurin</vendor></provides><configuration><jdkHome>$JAVA_HOME</jdkHome></configuration></toolchain>"
  done >> "$HOME/.m2/toolchains.xml"
  printf '</toolchains>\n' >> "$HOME/.m2/toolchains.xml"
  mkdir -p "$HOME/.groovy"
  cp "$ROOT/settings/grapeConfig.xml" "$HOME/.groovy/"
  grep -q 'oss\.sonatype\.org' /etc/hosts || echo "127.0.0.1 oss.sonatype.org" | sudo tee -a /etc/hosts > /dev/null
fi

git init -q "$SOURCE"
git -C "$SOURCE" remote add origin "$(field url)"
for attempt in 1 2 3; do
  git -C "$SOURCE" fetch -q --depth 1 origin "$(field ref)" >> "$LOG" 2>&1 && break
  [ "$attempt" != 3 ] || stop "clone failed"
  sleep 30
done
git -C "$SOURCE" checkout -q FETCH_HEAD >> "$LOG" 2>&1 || stop "clone failed"
git -C "$SOURCE" rev-parse HEAD > "$OUT/commit"

REPO_ARGS="-gs $ROOT/settings/google-mirror.xml -Daether.enhancedLocalRepository.trackingFilename=_harness.repositories"
REPO_ARGS="$REPO_ARGS -Daether.syncContext.named.time=120 -Daether.syncContext.named.retry=3 -Daether.syncContext.named.retry.wait=2000"
REPO_ARGS="$REPO_ARGS -Daether.connector.http.retryHandler.count=6 -Daether.connector.http.retryHandler.interval=15000 -Daether.connector.http.retryHandler.intervalMax=60000 -Daether.connector.http.retryHandler.serviceUnavailable=429,503"
[ -z "${M2_REPO:-}" ] || REPO_ARGS="$REPO_ARGS -Dmaven.repo.local=$M2_REPO"
export MVNW_REPOURL=https://maven-central.storage-download.googleapis.com/maven2

cd "$SOURCE/${SUBDIR:-.}" || stop "no directory $SUBDIR"
python3 -I "$ROOT/scripts/tests-prepare.py" "$SOURCE" "$PWD" >> "$LOG" 2>&1
if [ -n "$PRE" ]; then
  for attempt in 1 2 3; do
    (export MAVEN_ARGS="$REPO_ARGS" MAVEN_CONFIG="$REPO_ARGS"; eval "$PRE") >> "$LOG" 2>&1 && break
    [ "$attempt" != 3 ] || stop "pre failed"
    sleep 60
  done
fi

WRAPPER="$(bash "$ROOT/scripts/merapi-jdk.sh" "${MERAPI:-$ROOT/merapi}" "$JAVA_HOME" "$WORK/$NAME.jdk" 2>> "$LOG")" || stop "merapi missing"
VERSION=HARNESS-SNAPSHOT
INSTALLED="$LOCAL_REPOSITORY/io/github/roisoleil/merapi-maven/$VERSION"
mkdir -p "$INSTALLED"
cp "${MERAPI_MAVEN_JAR:-$ROOT/merapi-maven.jar}" "$INSTALLED/merapi-maven-$VERSION.jar" || stop "merapi missing"
echo "<project xmlns=\"http://maven.apache.org/POM/4.0.0\"><modelVersion>4.0.0</modelVersion><groupId>io.github.roisoleil</groupId><artifactId>merapi-maven</artifactId><version>$VERSION</version></project>" > "$INSTALLED/merapi-maven-$VERSION.pom"

export ECJ_COMPILER_ARGS="" ECJ_JVM_ARGS_FILE="$WORK/$NAME.jvm-args" ECJ_EFFECTIVE_POM=""
export MERAPI_JAVAC="$WRAPPER" MERAPI_MODE=in-process MERAPI_MAVEN_VERSION="$VERSION"
EFFECTIVE="$WORK/$NAME.effective-pom.xml"
rm -f "$ECJ_JVM_ARGS_FILE" "$EFFECTIVE"
EFFECTIVE_ARGS=$(grep -oE '(^| )(-(P|D)[^ ]+|(-f|--file) [^ ]+)' <<< "$CMD" | tr '\n' ' ')
if MAVEN_OPTS="-Xmx3g" timeout 300 mvn -B -q $REPO_ARGS $EFFECTIVE_ARGS -Dsort.skip=true -Dgib.disable=true -Dgib.enabled=false help:effective-pom -Doutput="$EFFECTIVE" >> "$LOG" 2>&1; then
  ECJ_EFFECTIVE_POM="$EFFECTIVE"
else
  echo "== effective pom failed" >> "$LOG"
fi
poms() { find . -name 'pom*.xml' -not -path '*/src/*' -not -path '*/target/*' -print0; }
PROC=""
if [ "$("$JAVA_HOME/bin/java" -XshowSettings:properties -version 2>&1 | sed -n 's/^ *java\.specification\.version = //p')" -ge 23 ] \
    && ! grep -qE -e '<proc>|maven\.compiler\.proc|-proc:' <<< "$CMD" \
    && ! poms | xargs -0 grep -qE -e '<proc>|maven\.compiler\.proc|-proc:' \
    && ! grep -qsE -e '<proc>|maven\.compiler\.proc|-proc:' "$EFFECTIVE"; then
  PROC="-Dmaven.compiler.proc=full"
fi
while IFS= read -r -d '' pom; do
  python3 "$ROOT/scripts/enable-ecj-maven.py" "$pom" merapi >> "$LOG" 2>&1
done < <(poms)

JVM_ARGS=""
if [ -s "$ECJ_JVM_ARGS_FILE" ]; then
  while IFS= read -r option; do
    ! "$JAVA_HOME/bin/java" "$option" -version > /dev/null 2>&1 || JVM_ARGS="$JVM_ARGS $option"
  done < <(sort -u "$ECJ_JVM_ARGS_FILE")
fi
BASE_OPTS="-Xmx4g -XX:+UseG1GC -Xss4m -Dgrape.config=$ROOT/settings/grapeConfig.xml --enable-native-access=ALL-UNNAMED$JVM_ARGS"
BUILD_SKIPS="-Dasciidoctor.skip=true -Dmaven.gitcommitid.skip=true"
[ "$(field no_build_skips)" != true ] || BUILD_SKIPS=""
TEST_ARGS="-Dmaven.test.failure.ignore=true -DskipITs=true -Dsurefire.runOrder=alphabetical -Dsurefire.rerunFailingTestsCount=0"
TEST_ARGS="$TEST_ARGS -Djunit.jupiter.execution.order.random.seed=20261228 -Dtests.seed=DEADBEEF"
export MAVEN_ARGS="$REPO_ARGS -Dsort.skip=true -Deditorconfig.skip=true -Dformatter.skip=true -Dspring-javaformat.skip=true -Dpgpverify.skip=true -Dgib.disable=true -Dgib.enabled=false -Daether.dependencyCollector.impl=bf $PROC $BUILD_SKIPS $TEST_ARGS"
export MAVEN_CONFIG="$MAVEN_ARGS"
TEST_CMD="$(sed -E 's/(^| )-DskipTests(=true)?( |$)/\1\3/g; s/ compile +test-compile( |$)/ test\1/' <<< "$CMD" | tr -s ' ')"
{ echo "== command: $TEST_CMD"; echo "== MAVEN_ARGS: $MAVEN_ARGS"; echo "== MAVEN_OPTS: $BASE_OPTS"; "$JAVA_HOME/bin/java" -version; "$WRAPPER" -version; } >> "$LOG" 2>&1

installed() { grep -rlE '>=$' --include=_harness.repositories "$LOCAL_REPOSITORY" 2> /dev/null | sort; }
installed > "$WORK/$NAME.installed"

between_runs() {
  comm -13 "$WORK/$NAME.installed" <(installed) | while IFS= read -r marker; do rm -rf "$(dirname "$marker")"; done
  find "$LOCAL_REPOSITORY" \( -name '*.lastUpdated' -o -name resolver-status.properties \) -delete
  [ "${GITHUB_ACTIONS:-}" = true ] || return 0
  sudo pkill -9 -x java
  docker ps -aq 2> /dev/null | xargs -r docker rm -f > /dev/null 2>&1
  sudo find /tmp -mindepth 1 -maxdepth 1 -newer "$SOURCE/.git/config" -exec rm -rf {} +
}

TRANSIENT='status code:? (429|5[0-9][0-9])|Could not acquire (read |write )?lock|Connection reset|[Cc]onnect(ion)? timed out|[Rr]ead timed out|Premature end of Content-Length'
run_side() {
  local side="$1" number="$2" attempt code start seconds
  for attempt in 1 2 3; do
    cd "$ROOT" || exit 1
    rm -rf "$DIR" "$RUN"
    mkdir -p "$RUN"
    cp -a "$SOURCE" "$DIR"
    cd "$DIR/${SUBDIR:-.}" || exit 1
    if [ "$side" = javac ]; then
      poms | xargs -0 -r sed -i -e 's#<compilerId>merapi</compilerId>#<compilerId>javac</compilerId>#' -e "s#<executable>$WRAPPER</executable>#<executable>$JAVA_HOME/bin/javac</executable>#"
      [ "$number" != 1 ] || diff -r --exclude=.git "$SOURCE" "$DIR" > "$OUT/pom-difference.txt"
    fi
    touch "$RUN/start"
    sleep 1
    start=$SECONDS
    MAVEN_OPTS="$BASE_OPTS -Xlog:class+load=info:file=$RUN/classload-%p.log:none:filecount=0" \
      timeout -k 60 "$SIDE_TIMEOUT" bash -c "$TEST_CMD" > "$RUN/build.log" 2>&1 < /dev/null
    code=$?
    seconds=$((SECONDS - start))
    [ "$attempt" -lt 3 ] && [ "$code" != 0 ] && [ "$code" != 124 ] && [ "$code" != 137 ] \
      && grep -E '^\[ERROR\].*(Could not (transfer|resolve|collect|find)|could not be resolved|Failed to read artifact)' "$RUN/build.log" | grep -qE "$TRANSIENT" || break
    between_runs
    sleep 60
  done
  python3 -I "$ROOT/scripts/class-digests.py" . > "$RUN/classes"
  python3 -I "$ROOT/scripts/tests-collect.py" . "$RUN" "$RUN/classes" "$OUT/$side-$number.json.gz" \
    --side "$side" --number "$number" --code "$code" --seconds "$seconds" --attempts "$attempt" || echo "== no result of $side $number" >> "$LOG"
  { head -c 60000000 "$RUN/build.log"; [ "$(stat -c %s "$RUN/build.log")" -le 60000000 ] || { echo; echo "== cut =="; tail -c 20000000 "$RUN/build.log"; }; } | gzip > "$OUT/$side-$number.log.gz"
  if [ -s "$OUT/differing-classes.txt" ]; then
    head -400 "$OUT/differing-classes.txt" | tar czf "$OUT/$side-$number-classes.tar.gz" --ignore-failed-read --verbatim-files-from -T - 2> /dev/null
  fi
  cd "$ROOT" || exit 1
  rm -rf "$DIR" "$RUN"
  between_runs
  echo "$NAME: $side run $number, exit $code, $seconds s"
}

enough_time() { [ $((SECONDS + 2 * SIDE_TIMEOUT + 300)) -lt "$TOTAL_TIME" ]; }

run_side javac 1
run_side merapi 1
if python3 -I "$ROOT/scripts/tests-verdict.py" needs-rerun "$OUT"; then
  python3 -I "$ROOT/scripts/tests-verdict.py" differing-classes "$OUT" > "$OUT/differing-classes.txt"
  if enough_time; then run_side merapi 2; run_side javac 2; fi
  if enough_time; then run_side javac 3; run_side merapi 3; fi
fi
python3 -I "$ROOT/scripts/tests-verdict.py" write "$OUT"
jq -r '"\(.name): \(.verdict) \(.reason), \(.compared // 0) tests on both sides, \(.stable // {} | length) stable differences, \(.unstable // {} | length) unstable"' "$OUT/verdict.json" | tr -d ':' | cut -c1-300
