#!/usr/bin/env bash
set -euo pipefail
SRC="$(realpath "$1")"
if [ -n "${2:-}" ]; then
  OUT="$(realpath -m "$2")"
  cargo build --release --locked --quiet --manifest-path "$SRC/Cargo.toml" --bin merapi
  mkdir -p "$(dirname "$OUT")"
  cp "$SRC/target/release/merapi" "$OUT.$$"
  mv -f "$OUT.$$" "$OUT"
  echo "built $OUT ($("$OUT" --version | head -1)) from $(git -C "$SRC" rev-parse --short HEAD)"
fi
if [ -n "${3:-}" ]; then
  JAR="$(realpath -m "$3")"
  cargo build --profile release-jni --locked --quiet --manifest-path "$SRC/Cargo.toml" -p merapi-jni --lib
  NATIVES="$(mktemp -d)"
  mkdir -p "$NATIVES/linux-$(uname -m)"
  cp "$SRC/target/release-jni/libmerapi_jni.so" "$NATIVES/linux-$(uname -m)/"
  rm -rf "$SRC/java/merapi-maven/target"
  mvn -B -q -f "$SRC/java/merapi-maven/pom.xml" package -Dmerapi.natives="$NATIVES"
  rm -rf "$NATIVES"
  BUILT="$(find "$SRC/java/merapi-maven/target" -maxdepth 1 -name 'merapi-maven-*.jar' ! -name '*-sources.jar' ! -name '*-javadoc.jar' | head -1)"
  [ -n "$BUILT" ] || { echo "no merapi-maven jar built" >&2; exit 1; }
  mkdir -p "$(dirname "$JAR")"
  cp "$BUILT" "$JAR.$$"
  mv -f "$JAR.$$" "$JAR"
  echo "built $JAR ($(unzip -l "$JAR" | grep -c 'libmerapi_jni') native libraries) from $(git -C "$SRC" rev-parse --short HEAD)"
fi
