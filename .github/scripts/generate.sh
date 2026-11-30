#!/usr/bin/env bash
# Rebuild published days in order from REBUILD_SINCE through today (KST).
# Any failed day restores data/ so a half-rebuilt archive is never committed.
set -euo pipefail

since="${REBUILD_SINCE:?Missing rebuild date}"
today="$(TZ=Asia/Seoul date +%F)"
[[ "$since" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && ! "$since" > "$today" ]]

restore() {
  # The spend record stays: the model calls were made even if the days are dropped.
  budget="$(cat data/state/llm-budget.json 2>/dev/null || true)"
  git checkout -q -- data
  git clean -qfd -- data
  if [[ -n "$budget" ]]; then printf '%s\n' "$budget" > data/state/llm-budget.json; fi
}
trap 'restore' ERR

python -m radar rewind --since "$since"
day="$since"
while [[ ! "$day" > "$today" ]]; do
  python -m radar run --date "$day"
  day="$(date -d "$day + 1 day" +%F)"
done
