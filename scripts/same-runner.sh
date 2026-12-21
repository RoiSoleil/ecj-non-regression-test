#!/usr/bin/env bash
# Builds the projects of a job with javac and with Merapi, one after the other on the same machine.
# usage: same-runner.sh alternate|warm    (PROJECTS, a JSON array, SAMPLY_INPUT and GITHUB_RUN_NUMBER come from the environment)
set -uo pipefail
MODE="$1"
case "$MODE" in alternate|warm) ;; *) echo "usage: same-runner.sh alternate|warm" >&2; exit 2 ;; esac
export SAME_RUNNER_MODE="$MODE"
mapfile -t names < <(jq -r '.[]' <<< "$PROJECTS")
for name in "${names[@]}"; do
  if [ "$MODE" = warm ]; then
    bash scripts/run-project.sh "$name" warmup javac </dev/null || echo "::warning::the warm-up build of $name failed"
    rm -f "results/$name-warmup."* "logs/$name-warmup.log"
  fi
  sum="$(cksum <<< "$name")"
  order=(javac merapi)
  [ $(( (${sum%% *} + ${GITHUB_RUN_NUMBER:-0}) % 2 )) = 0 ] || order=(merapi javac)
  position=0
  for label in "${order[@]}"; do
    position=$((position + 1))
    samply=""
    if [ "$label" = merapi ] && [ "${SAMPLY_INPUT:-}" != false ]; then samply="$PWD/samply"; fi
    SAMPLY_DIR="$samply" SAME_RUNNER_POSITION="$position" bash scripts/run-project.sh "$name" "$label" "$label" </dev/null \
      || echo "::warning::the build script of $name failed"
  done
done
