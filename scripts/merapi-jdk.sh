#!/usr/bin/env bash
set -euo pipefail
. "$(dirname "$0")/platform.sh"
MERAPI="$(realpath "$1")"
JDK="$(realpath "$2")"
OUT="$(realpath -m "$3")"
[ -x "$MERAPI" ] || { echo "no Merapi executable at $1" >&2; exit 1; }
[ -x "$JDK/bin/java" ] || { echo "no JDK at $2" >&2; exit 1; }
rm -rf "$OUT"
mkdir -p "$OUT/bin"
# Windows: symbolic links of the system, not the copies that ln -s makes there by default (an administrator, as on the
# runners, or the developer mode of Windows)
[ "$PLATFORM_OS" != windows ] || export MSYS=winsymlinks:nativestrict
for entry in "$JDK"/*; do
  [ "$(basename "$entry")" = bin ] || ln -s "$entry" "$OUT/$(basename "$entry")"
done
for tool in "$JDK"/bin/*; do
  [ "$(basename "$tool")" = "javac$EXE" ] || ln -s "$tool" "$OUT/bin/$(basename "$tool")"
done
if [ "$PLATFORM_OS" = windows ]; then
  # a shell script cannot be the javac of a JDK there: scripts/merapi-javac.rs, which build-merapi.sh put beside Merapi
  mkdir -p "$OUT/merapi"
  cp "$MERAPI" "$OUT/merapi/javac.exe"
  cp "$(dirname "$MERAPI")/merapi-javac.exe" "$OUT/bin/javac.exe"
  native_path "$OUT/bin/javac.exe"
  exit 0
fi
# macOS: not its own bash, which hides Merapi from samply (samply-record.sh)
SHELL_PROGRAM=/bin/bash
[ "$PLATFORM_OS" != macos ] || SHELL_PROGRAM="$BASH"
{
  echo '#!/usr/bin/env bash'
  echo '[ -z "${MERAPI_INVOCATIONS:-}" ] || printf '"'"'%s\n'"'"' "$*" >> "$MERAPI_INVOCATIONS"'
  if [ -n "${SAMPLY:-}" ] && [ -n "${SAMPLY_PREFIX:-}" ]; then
    echo 'case "$*" in -version|-fullversion|--version) ;; *)'
    printf '  PROFILE=%q-$(date +%%s%%N)-$$.json.gz\n' "$SAMPLY_PREFIX"
    printf '  SAMPLY=%q JAVA_HOME=%q bash %q "$PROFILE" %q -c '"'"'exec -a javac "$0" "$@"'"'"' %q "$@"\n' "$SAMPLY" "$JDK" "$(dirname "$(realpath "$0")")/samply-record.sh" "$SHELL_PROGRAM" "$MERAPI"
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
