# Sourced by the scripts that run on every platform: Linux, macOS (with the GNU tools of the setup-platform action) and
# Windows (Git Bash). Sets PLATFORM_OS (linux, macos, windows), PLATFORM_ARCH (x64, arm64) and EXE (.exe on Windows).
case "$(uname -s)" in
  Darwin) PLATFORM_OS=macos ;;
  MINGW*|MSYS*|CYGWIN*) PLATFORM_OS=windows ;;
  *) PLATFORM_OS=linux ;;
esac
# RUNNER_ARCH first: the uname of Git Bash may be that of the x64 emulation on an arm64 Windows
case "${RUNNER_ARCH:-$(uname -m)}" in
  ARM64|arm64|aarch64) PLATFORM_ARCH=arm64 ;;
  *) PLATFORM_ARCH=x64 ;;
esac
EXE=""
[ "$PLATFORM_OS" != windows ] || EXE=.exe

# The path in a form that both the shell and the native programs (java, python, git) understand: D:/a/b on Windows.
native_path() {
  if [ "$PLATFORM_OS" = windows ]; then cygpath -m "$1"; else printf '%s\n' "$1"; fi
}
