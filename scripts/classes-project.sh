#!/usr/bin/env bash
set -uo pipefail
SIDE_TIMEOUT="${SIDE_TIMEOUT:-3600}"
side_command() { printf '%s\n' "$1"; }
. "$(dirname "$0")/sides.sh" "$1" classes-verdict.py
STORE="$WORK/$NAME.classes"
rm -rf "$STORE"
trap 'cd "$ROOT"; rm -rf "$STORE" "$SOURCE" "$DIR" "$RUN" "$WORK/$NAME.jdk" "$WORK/$NAME.jvm-args" "$WORK/$NAME.effective-pom.xml" "$WORK/$NAME.installed" "$WORK/$NAME.gradle"' EXIT
export GRADLE_USER_HOME="$WORK/$NAME.gradle"
mkdir -p "$GRADLE_USER_HOME/init.d"
cp "$ROOT/settings/mirror.init.gradle.kts" "$ROOT/settings/merapi.init.gradle.kts" "$GRADLE_USER_HOME/init.d/"

verdict() { python3 -I "$ROOT/scripts/classes-verdict.py" "$@"; }

run_side() {
  local side="$1" number="$2" attempt code start seconds
  for attempt in 1 2 3; do
    prepare_side "$side"
    rm -rf "$STORE/$side-$number"
    mkdir -p "$STORE/$side-$number"
    if [ "$side" = javac ]; then export MERAPI_JAVAC="" MERAPI_INVOCATIONS=""; else export MERAPI_JAVAC="$WRAPPER" MERAPI_INVOCATIONS="$RUN/invocations"; fi
    start=$SECONDS
    MAVEN_OPTS="$BASE_OPTS -Xlog:class+load=info:file=$RUN/classload-%p.log:none:filecount=0 -Dorg.slf4j.simpleLogger.log.org.apache.maven.plugin.compiler=debug" \
      timeout -k 60 "$SIDE_TIMEOUT" bash -c "$SIDE_CMD" > "$RUN/build.log" 2>&1 < /dev/null
    code=$?
    seconds=$((SECONDS - start))
    [ "$attempt" -lt 3 ] && [ "$code" != 0 ] && [ "$code" != 124 ] && [ "$code" != 137 ] \
      && grep -E '^\[ERROR\].*(Could not (transfer|resolve|collect|find)|could not be resolved|Failed to read artifact)|^ *> ' "$RUN/build.log" | grep -qE "$TRANSIENT" || break
    between_runs
    sleep 60
  done
  python3 -I "$ROOT/scripts/classes-collect.py" . "$RUN" "$STORE/$side-$number" "$OUT/$side-$number.json" \
    "$side" "$number" "$code" "$seconds" "$attempt" >> "$LOG" 2>&1 || echo "== no result of $side $number" >> "$LOG"
  [ "$code" = 0 ] || grep -v '^\[DEBUG\]' "$RUN/build.log" | tail -c 2000000 | gzip > "$OUT/$side-$number.log.gz"
  cd "$ROOT" || exit 1
  rm -rf "$DIR" "$RUN"
  between_runs
  echo "$NAME: $side run $number, exit $code, $seconds s"
}

run_side javac 1
run_side merapi 1
if [ -f "$OUT/javac-1.json" ] && [ -f "$OUT/merapi-1.json" ] && verdict compare "$OUT" "$STORE"; then
  verdict verify "$OUT" "$STORE" "$WORK" >> "$LOG" 2>&1
  run_side javac 2
  [ ! -f "$OUT/javac-2.json" ] || verdict control "$OUT" "$STORE" >> "$LOG" 2>&1
  verdict pack "$OUT" "$STORE" >> "$LOG" 2>&1
fi
verdict write "$OUT"
rm -f "$OUT"/javac-?.json "$OUT"/merapi-?.json "$OUT/comparison.json" "$WORK"/verify-*.txt
gzip -f "$LOG"
jq -r '"\(.name): \(.verdict) \(.reason), \(.shared // 0) shared, \(.identical // 0) identical, \(.normalized // 0) normalized, \(.residual // {} | length) different"' "$OUT/verdict.json" | tr -d ':' | cut -c1-300
