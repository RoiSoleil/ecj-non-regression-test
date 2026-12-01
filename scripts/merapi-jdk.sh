#!/usr/bin/env bash
set -euo pipefail
MERAPI="$(realpath "$1")"
JDK="$(realpath "$2")"
OUT="$(realpath -m "$3")"
[ -x "$MERAPI" ] || { echo "no Merapi executable at $1" >&2; exit 1; }
[ -x "$JDK/bin/java" ] || { echo "no JDK at $2" >&2; exit 1; }
rm -rf "$OUT"
mkdir -p "$OUT/bin"
for entry in "$JDK"/*; do
  [ "$(basename "$entry")" = bin ] || ln -s "$entry" "$OUT/$(basename "$entry")"
done
for tool in "$JDK"/bin/*; do
  [ "$(basename "$tool")" = javac ] || ln -s "$tool" "$OUT/bin/$(basename "$tool")"
done
{
  echo '#!/usr/bin/env bash'
  echo '[ -z "${MERAPI_INVOCATIONS:-}" ] || printf '"'"'%s\n'"'"' "$*" >> "$MERAPI_INVOCATIONS"'
  if [ -n "${SAMPLY:-}" ] && [ -n "${SAMPLY_PREFIX:-}" ]; then
    echo 'case "$*" in -version|-fullversion|--version) ;; *)'
    printf '  PROFILE=%q-$(date +%%s%%N)-$$.json.gz\n' "$SAMPLY_PREFIX"
    echo '  exec 7>&1 8>&2'
    printf '  JAVA_HOME=%q MERAPI_STARTED="$PROFILE.started" MERAPI_STATUS="$PROFILE.status" %q record --save-only --no-open --unstable-presymbolicate -o "$PROFILE" -- /bin/bash -c '"'"': > "$MERAPI_STARTED"; (exec -a javac "$0" "$@" 1>&7 2>&8 7>&- 8>&-); echo $? > "$MERAPI_STATUS"'"'"' %q "$@" > "$PROFILE.log" 2>&1\n' "$JDK" "$SAMPLY" "$MERAPI"
    echo '  exec 7>&- 8>&-'
    echo '  [ -s "$PROFILE.log" ] || rm -f "$PROFILE.log"'
    echo '  if [ -s "$PROFILE.status" ]; then status="$(cat "$PROFILE.status")"; rm -f "$PROFILE.status" "$PROFILE.started"; exit "$status"; fi'
    echo '  if [ -e "$PROFILE.started" ]; then rm -f "$PROFILE.started"; echo "error: samply stopped before Merapi ended (see $PROFILE.log)" >&2; exit 3; fi'
    echo '  rm -f "$PROFILE" "${PROFILE%.gz}.syms.json"'
    echo ';; esac'
  fi
  printf 'JAVA_HOME=%q exec -a javac %q "$@"\n' "$JDK" "$MERAPI"
} > "$OUT/bin/javac"
chmod +x "$OUT/bin/javac"
echo "$OUT/bin/javac"
