#!/usr/bin/env bash
set -euo pipefail
usage() { echo "usage: classes-run.sh <tag or commit of Merapi> [--projects a,b] [--previous <run>]" >&2; exit 1; }
REPOSITORY=RoiSoleil/ecj-non-regression-test
MERAPI="${1:-}"
[ -n "$MERAPI" ] && [[ "$MERAPI" != -* ]] || usage
shift
FIELDS=(-f "merapi=$MERAPI")
while [ $# -gt 0 ]; do
  [ $# -ge 2 ] || usage
  case "$1" in
    --projects) FIELDS+=(-f "projects=$2") ;;
    --previous) FIELDS+=(-f "previous=$2") ;;
    *) usage ;;
  esac
  shift 2
done
gh api "repos/RoiSoleil/merapi/commits/$MERAPI" --jq '"Merapi " + .sha' || { echo "unknown tag or commit: $MERAPI" >&2; exit 1; }
gh workflow run classes-comparison.yml -R "$REPOSITORY" --ref classes-comparison "${FIELDS[@]}"
