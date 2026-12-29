#!/usr/bin/env bash
set -euo pipefail
WORKFLOW=classes-comparison.yml
RUN="${PREVIOUS:-}"
if [ -z "$RUN" ]; then
  RUN="$(gh run list -R "$GITHUB_REPOSITORY" -w "$WORKFLOW" -s success -L 100 --json databaseId,displayTitle \
    --jq "[.[] | select(.databaseId != ${GITHUB_RUN_ID:-0} and (.displayTitle | endswith(\", all projects\")))][0].databaseId // empty")"
fi
[ -n "$RUN" ] || RUN="$(jq -r '.previous // empty' classes-run.json)"
[[ "$RUN" =~ ^[0-9]+$ ]] || { echo "no previous run" >&2; exit 1; }
gh run download "$RUN" -R "$GITHUB_REPOSITORY" -n report -D previous >&2
echo "$RUN"
