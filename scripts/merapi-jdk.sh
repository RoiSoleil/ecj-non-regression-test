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
    printf '  SAMPLY=%q JAVA_HOME=%q bash %q "$PROFILE" /bin/bash -c '"'"'exec -a javac "$0" "$@"'"'"' %q "$@"\n' "$SAMPLY" "$JDK" "$(dirname "$(realpath "$0")")/samply-record.sh" "$MERAPI"
    echo '  status=$?'
    echo '  [ -s "$PROFILE.log" ] || rm -f "$PROFILE.log"'
    echo '  [ -e "$PROFILE.notstarted" ] || { rm -f "$PROFILE.stopped"; exit "$status"; }'
    echo '  rm -f "$PROFILE.notstarted" "$PROFILE.stopped"'
    echo ';; esac'
  fi
  printf 'JAVA_HOME=%q exec -a javac %q "$@"\n' "$JDK" "$MERAPI"
} > "$OUT/bin/javac"
chmod +x "$OUT/bin/javac"
echo "$OUT/bin/javac"
