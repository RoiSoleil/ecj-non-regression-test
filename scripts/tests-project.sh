#!/usr/bin/env bash
set -uo pipefail
TOTAL_TIME="${TOTAL_TIME:-18000}"
SIDE_ARGS="-Dmaven.test.failure.ignore=true -DskipITs=true -Dsurefire.runOrder=alphabetical -Dsurefire.rerunFailingTestsCount=0"
SIDE_ARGS="$SIDE_ARGS -Djunit.jupiter.execution.order.random.seed=20261228 -Dtests.seed=DEADBEEF"
side_command() { sed -E 's/(^| )-DskipTests(=true)?( |$)/\1\3/g; s/ compile +test-compile( |$)/ test\1/' <<< "$1" | tr -s ' '; }
. "$(dirname "$0")/sides.sh" "$1" tests-verdict.py

run_side() {
  local side="$1" number="$2" attempt code start seconds
  for attempt in 1 2 3; do
    prepare_side "$side"
    start=$SECONDS
    MAVEN_OPTS="$BASE_OPTS -Xlog:class+load=info:file=$RUN/classload-%p.log:none:filecount=0" \
      timeout -k 60 "$SIDE_TIMEOUT" bash -c "$SIDE_CMD" > "$RUN/build.log" 2>&1 < /dev/null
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
