#!/usr/bin/env bash
# Game day 2 (docs/game-days/README.md): the backoffice failing, Redis restarting and
# the spending kill switch, under a constant load of 20 customers.
#
#   evals/gameday/dependency-failure.sh <name>      e.g. 2026-11-22-dependency-failure
#
# Writes results/gamedays/<name>/: the load test's files, timeline.md (every action
# with its UTC time) and integrity.json. Free: scripted demo mode.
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
note "load started: 20 customers for 720 s (evals/load/run.sh)"
gameday_start
start_load 20 720

pause 60
note "backoffice down: every agent route answers an error"
evals/gameday/faults.sh set backoffice-down '{"target":"*","mode":"error","rate":1}' >>"$timeline"
pause 120
note "backoffice back: faults cleared"
evals/gameday/faults.sh clear >>"$timeline"

pause 120
note "Redis restart: kubectl delete pod redis-0 (its volume keeps the data)"
kubectl -n northwind delete pod redis-0 --wait=false >/dev/null
kubectl -n northwind wait --for=condition=Ready pod/redis-0 --timeout=120s >/dev/null
note "redis-0 ready again"

pause 120
note "kill switch: northwind-api spending pause"
kubectl -n northwind exec deploy/api -- northwind-api spending pause >>"$timeline" 2>&1
pause 60
note "kill switch: northwind-api spending resume"
kubectl -n northwind exec deploy/api -- northwind-api spending resume >>"$timeline" 2>&1

wait_for_load
note "load finished"
mv "$repo_root/results/load/gameday-$name"/* "$out/"
rmdir "$repo_root/results/load/gameday-$name"

pause 60
note "integrity check since $start"
uv run python evals/gameday/check_integrity.py --since "$start" --out "$out/integrity.json" \
  >/dev/null && note "integrity check passed" || note "integrity check FAILED"
kubectl -n northwind get pods -o wide >"$out/pods-after.txt"
