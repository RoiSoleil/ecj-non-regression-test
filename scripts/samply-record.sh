#!/usr/bin/env bash
set -uo pipefail

PROFILE="$1"
shift
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
TAG="samply-record-$$-$RANDOM$RANDOM"
mkfifo "$WORK/status"
rm -f "$PROFILE" "${PROFILE%.gz}.syms.json" "$PROFILE.log" "$PROFILE.notstarted" "$PROFILE.stopped"

exec 5<&0 7>&1 8>&2
"$SAMPLY" record --save-only --no-open --unstable-presymbolicate --rate "${SAMPLY_RATE:-1000}" -o "$PROFILE" -- \
  /usr/bin/env SAMPLY_RECORD_TAG="$TAG" /bin/bash -c 'work="$1"; shift; : > "$work/started"; "$@" 1>&7 2>&8 7>&- 8>&-; echo $? > "$work/status"' \
  _ "$WORK" "$@" <&5 5<&- >> "$PROFILE.log" 2>&1 &
SAMPLY_PID=$!
exec 5<&- 7>&- 8>&-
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
kill_lingering() {
  local pids
  pids="$(lingering)"
  [ -n "$pids" ] || return 0
  echo "samply-record: killing the processes $1: $(echo $pids)" >> "$PROFILE.log"
  ps -o pid=,args= -p "$(echo $pids | tr ' ' ,)" 2>/dev/null | cut -c1-300 | sed 's/^/samply-record:   /' >> "$PROFILE.log"
  kill -TERM $pids 2>/dev/null
  sleep 2
  pids="$(lingering)"
  [ -z "$pids" ] || kill -KILL $pids 2>/dev/null
}
if [ -z "$STATUS" ]; then
  kill_lingering "of the command, which samply left running"
elif [ -n "$(lingering)" ]; then
  for _ in $(seq $((${SAMPLY_LINGER:-10} * 2))); do
    sleep 0.5
    [ -n "$(lingering)" ] || break
  done
  kill_lingering "left by the command"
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
  : > "$PROFILE.stopped"
  exit 3
fi
: > "$PROFILE.notstarted"
exit 125
