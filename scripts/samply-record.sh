#!/usr/bin/env bash
set -uo pipefail

PROFILE="$1"
shift
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
TAG="samply-record-$$-$RANDOM$RANDOM"
mkfifo "$WORK/status"
rm -f "$PROFILE" "${PROFILE%.gz}.syms.json" "$PROFILE.log"

exec 7>&1 8>&2
"$SAMPLY" record --save-only --no-open --unstable-presymbolicate --rate "${SAMPLY_RATE:-1000}" -o "$PROFILE" -- \
  /usr/bin/env SAMPLY_RECORD_TAG="$TAG" /bin/bash -c 'work="$1"; shift; : > "$work/started"; "$@" 1>&7 2>&8 7>&- 8>&-; echo $? > "$work/status"' \
  _ "$WORK" "$@" >> "$PROFILE.log" 2>&1 &
SAMPLY_PID=$!
exec 7>&- 8>&-
exec 6<>"$WORK/status"

STATUS=""
until read -r -t 1 STATUS <&6; do
  if ! kill -0 "$SAMPLY_PID" 2>/dev/null; then
    read -r -t 1 STATUS <&6 || STATUS=""
    break
  fi
done

lingering() {
  grep -l -a -z -x -F "SAMPLY_RECORD_TAG=$TAG" /proc/[0-9]*/environ 2>/dev/null | cut -d/ -f3
}
if [ -n "$STATUS" ] && [ -n "$(lingering)" ]; then
  for _ in $(seq $((${SAMPLY_LINGER:-10} * 2))); do
    sleep 0.5
    [ -n "$(lingering)" ] || break
  done
  PIDS="$(lingering)"
  if [ -n "$PIDS" ]; then
    echo "samply-record: killing the processes left by the command: $(echo $PIDS)" >> "$PROFILE.log"
    kill -TERM $PIDS 2>/dev/null
    sleep 2
    PIDS="$(lingering)"
    [ -z "$PIDS" ] || kill -KILL $PIDS 2>/dev/null
  fi
fi

if ! timeout "${SAMPLY_TIMEOUT:-900}" tail --pid="$SAMPLY_PID" -s 0.05 -f /dev/null; then
  echo "samply-record: samply did not write the profile within ${SAMPLY_TIMEOUT:-900} seconds, killed" >> "$PROFILE.log"
  kill -KILL "$SAMPLY_PID" 2>/dev/null
  rm -f "$PROFILE" "${PROFILE%.gz}.syms.json"
fi
wait "$SAMPLY_PID" 2>/dev/null

if [ -n "$STATUS" ]; then
  exit "$STATUS"
fi
rm -f "$PROFILE" "${PROFILE%.gz}.syms.json"
if [ -e "$WORK/started" ]; then
  echo "error: samply stopped before the command ended (see $PROFILE.log)" >&2
  exit 3
fi
exit 125
