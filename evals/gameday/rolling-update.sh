#!/usr/bin/env bash
# Game day 3 (docs/game-days/README.md): a rolling update of the API and the worker
# during active conversations, then a rollback of the API, under 20 customers.
#
#   evals/gameday/rolling-update.sh <name>      e.g. 2026-11-22-rolling-update
#
# Writes results/gamedays/<name>/: the load test's files, timeline.md (every action
# with its UTC time), rollout.txt and integrity.json. Free: scripted demo mode.
set -euo pipefail

name="${1:?usage: $0 <name>}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out="$repo_root/results/gamedays/$name"
cd "$repo_root"
mkdir -p "$out"
timeline="$out/timeline.md"

note() {
  printf -- "- %s %s\n" "$(date -u +%H:%M:%S)" "$*" | tee -a "$timeline"
}

# Cleanup on any exit, including errors and interruptions: evals/gameday/lib.sh.
# shellcheck source=evals/gameday/lib.sh
source "$repo_root/evals/gameday/lib.sh"

start="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf "# Timeline (UTC), game day %s\n\n" "$name" >"$timeline"
kubectl -n northwind rollout history deployment/api >"$out/rollout.txt"
note "load started: 20 customers for 480 s (evals/load/run.sh)"
gameday_start
start_load 20 480

pause 60
note "rolling update: kubectl rollout restart deployment/api deployment/worker"
kubectl -n northwind rollout restart deployment/api deployment/worker >>"$timeline"
kubectl -n northwind rollout status deployment/api --timeout=300s >/dev/null
kubectl -n northwind rollout status deployment/worker --timeout=300s >/dev/null
note "rolling update complete"

pause 120
note "rollback: kubectl rollout undo deployment/api"
kubectl -n northwind rollout undo deployment/api >>"$timeline"
kubectl -n northwind rollout status deployment/api --timeout=300s >/dev/null
note "rollback complete"
{
  echo
  echo "After the restart and the undo:"
  kubectl -n northwind rollout history deployment/api
} >>"$out/rollout.txt"

wait_for_load
note "load finished"
mv "$repo_root/results/load/gameday-$name"/* "$out/"
rmdir "$repo_root/results/load/gameday-$name"

pause 60
note "integrity check since $start"
uv run python evals/gameday/check_integrity.py --since "$start" --out "$out/integrity.json" \
  >/dev/null && note "integrity check passed" || note "integrity check FAILED"
kubectl -n northwind get pods -o wide >"$out/pods-after.txt"
