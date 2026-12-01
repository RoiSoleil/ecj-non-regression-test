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
    printf '  JAVA_HOME=%q MERAPI_STATUS="$PROFILE.status" %q record --save-only --no-open --unstable-presymbolicate -o "$PROFILE" -- /bin/bash -c '"'"'(exec -a javac "$0" "$@"); echo $? > "$MERAPI_STATUS"'"'"' %q "$@"\n' "$JDK" "$SAMPLY" "$MERAPI"
    echo '  if [ -s "$PROFILE.status" ]; then status="$(cat "$PROFILE.status")"; rm -f "$PROFILE.status"; exit "$status"; fi'
    echo '  rm -f "$PROFILE" "${PROFILE%.gz}.syms.json"'
    echo ';; esac'
  fi
  printf 'JAVA_HOME=%q exec -a javac %q "$@"\n' "$JDK" "$MERAPI"
} > "$OUT/bin/javac"
chmod +x "$OUT/bin/javac"
echo "$OUT/bin/javac"
