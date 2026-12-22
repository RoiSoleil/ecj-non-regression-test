#!/usr/bin/env bash
# Compiles the sources of some JDK modules (src.zip of the running JDK) with the batch compiler in $ECJ_JAR.
# The modules are patched into the running JDK, so only the sources of the module itself are compiled.
set -uo pipefail
. "$(dirname "$0")/platform.sh"
# java.desktop on Linux only: on macOS and Windows, src.zip has sources of the X11 and GTK toolkits without the classes
# that they need, and javac does not compile them either
MODULES="${JDK_MODULES:-java.base java.xml java.net.http$([ "$PLATFORM_OS" != linux ] || echo " java.desktop")}"
if [ -n "${JDK_SRC_DIR:-}" ]; then
  ln -sfn "$JDK_SRC_DIR" src
elif [ -f "$JAVA_HOME/lib/src.zip" ]; then
  # the measured build runs again in the same directory; Git Bash has no unzip
  if [ -d src ]; then :
  elif command -v unzip >/dev/null; then unzip -q "$JAVA_HOME/lib/src.zip" -d src
  else mkdir src && (cd src && "$JAVA_HOME/bin/jar" xf "$JAVA_HOME/lib/src.zip")
  fi
else
  echo "no JDK sources: set JDK_SRC_DIR or use a JDK that ships lib/src.zip" >&2
  exit 1
fi
RELEASE="$(java -XshowSettings:properties -version 2>&1 | sed -n 's/.*java.specification.version = //p' | tr -d '\r')"
status=0
for m in $MODULES; do
  find "src/$m" -name '*.java' ! -name module-info.java ! -path '*/snippet-files/*' > "files-$m.txt"
  echo "== $m ($(wc -l < "files-$m.txt") files)"
  [ -s "files-$m.txt" ] || { echo "no sources found for $m" >&2; exit 1; }
  # -proceedOnError keeps going after the first error; the default limit of 100 problems per unit would hide errors
  if [ -n "${MERAPI_JAVAC:-}" ]; then
    "$MERAPI_JAVAC" -nowarn -Xmaxerrs 1000000 -proc:none --patch-module "$m=src/$m" -d "out-$m" "@files-$m.txt" || status=1
  elif [ -z "${ECJ_JAR:-}" ]; then
    # reference run with javac (the same JVM flags as for ECJ); -d to a scratch directory as javac has no "-d none".
    # No --release: it only gives the exported API, so a patched module would not see the internal packages that
    # other modules export to it (java.net.http: jdk.internal.util, sun.net; java.desktop: 1429 errors)
    java ${HEAP_OPTS:--Xms4g -Xmx4g -XX:+UseG1GC} ${JFR_OPTS:-} ${GC_OPTS:-} -m jdk.compiler/com.sun.tools.javac.Main -nowarn -Xmaxerrs 1000000 \
      -proc:none --patch-module "$m=src/$m" -d "out-$m" "@files-$m.txt" || status=1
  else
    # on Windows, ECJ finds the files of --patch-module by the prefix <path>\ in the file names as they are given
    # (Main.handlePatchModule): with / in them, no source file belongs to the module
    patch="src/$m"
    if [ "$PLATFORM_OS" = windows ]; then
      patch="src\\$m"
      sed -i 's#/#\\#g' "files-$m.txt"
    fi
    java ${HEAP_OPTS:--Xms4g -Xmx4g -XX:+UseG1GC} ${JFR_OPTS:-} ${GC_OPTS:-} -cp "$ECJ_JAR" org.eclipse.jdt.internal.compiler.batch.Main "-$RELEASE" -nowarn -maxProblems 1000000 \
      -proceedOnError --patch-module "$m=$patch" -d none "@files-$m.txt" || status=1
  fi
done
exit $status
