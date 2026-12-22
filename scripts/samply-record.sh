#!/usr/bin/env bash
set -uo pipefail

PROFILE="$1"
shift
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
. "$(dirname "$0")/platform.sh"
if [ "$PLATFORM_OS" = windows ]; then
  # samply records the whole system with xperf (ETW) and keeps the process tree of the command. It ends with the command,
  # and exits 0 whatever its exit code. The command and its output go through files: a native program is in between.
  # SAMPLY_SYMBOLS: the directory of the .pdb files, which samply looks for in its working directory
  rm -f "$PROFILE" "${PROFILE%.gz}.syms.json" "$PROFILE.log" "$PROFILE.notstarted" "$PROFILE.stopped"
  : > "$WORK/output"
  {
    printf 'cd %q\n: > %q\n' "$PWD" "$WORK/started"
    printf '%q ' "$@"
    printf '> %q 2>&1\necho $? > %q\n' "$WORK/output" "$WORK/status"
  } > "$WORK/command.sh"
  (cd "${SAMPLY_SYMBOLS:-.}" && timeout -k 60 "$((${BUILD_TIMEOUT:-5400} + ${SAMPLY_TIMEOUT:-900}))" \
    "$SAMPLY" record ${SAMPLY_FLAGS:-} --save-only --no-open --unstable-presymbolicate --rate "${SAMPLY_RATE:-1000}" -o "$(native_path "$PROFILE")" \
    -- "$(native_path "$(command -v bash)")" "$(native_path "$WORK/command.sh")") > "$PROFILE.log" 2>&1
  echo "samply-record: samply exited with $?, profile of $(stat -c %s "$PROFILE" 2>/dev/null || echo 0) bytes" >> "$PROFILE.log"
  cat "$WORK/output"
  [ ! -s "$WORK/status" ] || exit "$(cat "$WORK/status")"
  if [ -e "$WORK/started" ]; then : > "$PROFILE.stopped"; exit 3; fi
  : > "$PROFILE.notstarted"
  exit 125
fi
TAG="samply-record-$$-$RANDOM$RANDOM"
mkfifo "$WORK/status"
rm -f "$PROFILE" "${PROFILE%.gz}.syms.json" "$PROFILE.log" "$PROFILE.notstarted" "$PROFILE.stopped"

SHELL_COMMAND=(/usr/bin/env SAMPLY_RECORD_TAG="$TAG" /bin/bash)
if [ "$PLATFORM_OS" = macos ]; then
  # samply reaches the processes there through DYLD_INSERT_LIBRARIES. The programs of macOS (/bin/sh, /usr/bin/env) lose
  # it, and all that they start, or are killed by it when SIP is off, as on the runners of GitHub: a bash that is not
  # one of them. With SAMPLY_ONLY_JAVA the command only gets the value as SAMPLY_DYLD, for the java of Maven
  # (run-project.sh). The tag stays out of the arguments, which ps shows too
  printf '%s' "$TAG" > "$WORK/tag"
  SHELL_COMMAND=("$BASH")
fi
exec 5<&0 7>&1 8>&2
"$SAMPLY" record --save-only --no-open --unstable-presymbolicate --rate "${SAMPLY_RATE:-1000}" -o "$PROFILE" -- \
  "${SHELL_COMMAND[@]}" -c 'work="$1"; shift; if [ -f "$work/tag" ]; then export SAMPLY_RECORD_TAG="$(<"$work/tag")" SAMPLY_DYLD="${DYLD_INSERT_LIBRARIES:-}"; [ -z "${SAMPLY_ONLY_JAVA:-}" ] || unset DYLD_INSERT_LIBRARIES SAMPLY_ONLY_JAVA; fi; : > "$work/started"; "$@" 1>&7 2>&8 7>&- 8>&-; echo $? > "$work/status"' \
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
  if [ "$PLATFORM_OS" = macos ]; then
    # -E: with the environment. In a file first: the grep must not find itself
    /bin/ps -A -E -ww -o pid=,command= > "$WORK/ps" 2>/dev/null
    grep -a -F "SAMPLY_RECORD_TAG=$TAG" "$WORK/ps" | awk '{print $1}'
    return
  fi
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
