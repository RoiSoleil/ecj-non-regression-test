#!/usr/bin/env bash
set -euo pipefail
# Native binaries of the platform it runs on; on Windows <output> gets the .exe extension, and its directory also the
# merapi-javac.exe that merapi-jdk.sh needs.
. "$(dirname "$0")/platform.sh"
SRC="$(realpath "$1")"
if [ "$PLATFORM_OS" = windows ]; then
  # the names of the functions, for samply: in .pdb files beside the binaries, with the private functions only when there
  # is debug information (an ELF file has them in its symbol table)
  export CARGO_PROFILE_RELEASE_DEBUG=line-tables-only CARGO_PROFILE_RELEASE_JNI_DEBUG=line-tables-only
fi
if [ -n "${2:-}" ]; then
  OUT="$(realpath -m "$2")$EXE"
  cargo build --release --locked --quiet --manifest-path "$SRC/Cargo.toml" --bin merapi
  mkdir -p "$(dirname "$OUT")"
  cp "$SRC/target/release/merapi$EXE" "$OUT.$$"
  mv -f "$OUT.$$" "$OUT"
  if [ "$PLATFORM_OS" = windows ]; then
    cp "$SRC/target/release/merapi.pdb" "$(dirname "$OUT")/"
    rustc --edition 2024 -O -o "$(native_path "$(dirname "$OUT")")/merapi-javac.exe" "$(native_path "$(dirname "$(realpath "$0")")")/merapi-javac.rs"
  fi
  echo "built $OUT ($("$OUT" --version | head -1)) from $(git -C "$SRC" rev-parse --short HEAD)"
fi
if [ -n "${3:-}" ]; then
  JAR="$(realpath -m "$3")"
  cargo build --profile release-jni --locked --quiet --manifest-path "$SRC/Cargo.toml" -p merapi-jni --lib
  NATIVES="$(mktemp -d)"
  # the names of MerapiNative.platform()
  case "$PLATFORM_ARCH" in arm64) MACHINE=aarch64 ;; *) MACHINE=x86_64 ;; esac
  case "$PLATFORM_OS" in windows) LIBRARY=merapi_jni.dll ;; macos) LIBRARY=libmerapi_jni.dylib ;; *) LIBRARY=libmerapi_jni.so ;; esac
  mkdir -p "$NATIVES/$PLATFORM_OS-$MACHINE"
  cp "$SRC/target/release-jni/$LIBRARY" "$NATIVES/$PLATFORM_OS-$MACHINE/"
  [ "$PLATFORM_OS" != windows ] || cp "$SRC/target/release-jni/merapi_jni.pdb" "$(dirname "$JAR")/"
  rm -rf "$SRC/java/merapi-maven/target"
  mvn -B -q -f "$SRC/java/merapi-maven/pom.xml" package -Dmerapi.natives="$(native_path "$NATIVES")"
  rm -rf "$NATIVES"
  BUILT="$(find "$SRC/java/merapi-maven/target" -maxdepth 1 -name 'merapi-maven-*.jar' ! -name '*-sources.jar' ! -name '*-javadoc.jar' | head -1)"
  [ -n "$BUILT" ] || { echo "no merapi-maven jar built" >&2; exit 1; }
  mkdir -p "$(dirname "$JAR")"
  cp "$BUILT" "$JAR.$$"
  mv -f "$JAR.$$" "$JAR"
  echo "built $JAR ($(jar tf "$(native_path "$JAR")" | grep -c 'merapi_jni\.') native libraries) from $(git -C "$SRC" rev-parse --short HEAD)"
fi
