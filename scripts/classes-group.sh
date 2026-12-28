#!/usr/bin/env bash
set -uo pipefail
GROUP_TIME="${GROUP_TIME:-16200}"
while IFS= read -r name; do
  if [ "$SECONDS" -gt "$GROUP_TIME" ]; then
    mkdir -p "out/$name"
    echo "no time left in the job" > "out/$name/status"
    python3 -I scripts/classes-verdict.py write "out/$name"
    continue
  fi
  bash scripts/classes-project.sh "$name" < /dev/null
done < <(jq -r '.[]' <<< "$PROJECTS")
