#!/usr/bin/env bash
# Game day 1 (docs/game-days/README.md): API pods killed mid-conversation, including
# during bookings' execution, under a constant load of 20 customers.
#
#   evals/gameday/pod-loss.sh <name> [sigkill|delete]      e.g. 2026-11-22-pod-crash
#
# sigkill (default): SIGKILL to an API container's process, sent from the node with
# crictl: a crash. No preStop, no SIGTERM, no lease released; Kubernetes restarts the
# container in the same pod. delete: `kubectl delete pod --grace-period=0 --force`,
# which the first run used: the pod leaves the API at once, but the kubelet still stops
# the container with its minimum grace period (about 2 s), so turns that end within it
# finish normally (docs/game-days/01-api-pod-loss.md).
#
# Writes results/gamedays/<name>/: the load test's files, timeline.md (every action
# with its UTC time) and integrity.json. Free: scripted demo mode.
set -euo pipefail

name="${1:?usage: $0 <name> [sigkill|delete]}"
mode="${2:-sigkill}"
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
note "load started: 20 customers for 600 s (evals/load/run.sh)"
gameday_start
start_load 20 600

pause 60
note "steady state checked by the load test's first minute; fault: 4 s latency on appointments.book"
evals/gameday/faults.sh set slow-bookings \
  '{"target":"appointments.book","mode":"latency","latency_ms":4000,"rate":1}' >>"$timeline"

pause 30
node=k3d-northwind-server-0
previous=""
for kill in 1 2 3 4 5 6; do
  # A pod whose API container is running and that was not hit last time: a container
  # killed again and again goes into Kubernetes' restart back-off (CrashLoopBackOff),
  # as the first SIGKILL run showed (docs/game-days/01-api-pod-loss.md).
  pod="$(kubectl -n northwind get pods -l app.kubernetes.io/name=api -o \
    jsonpath='{range .items[?(@.status.containerStatuses[0].state.running)]}{.metadata.name}{"\n"}{end}' \
    | grep -vx "${previous:-none}" | head -1)"
  previous="$pod"
  if [ "$mode" = delete ]; then
    note "kill $kill: kubectl delete pod $pod --grace-period=0 --force"
    kubectl -n northwind delete pod "$pod" --grace-period=0 --force >/dev/null 2>&1 || true
  else
    container="$(docker exec "$node" crictl ps --name '^api$' --label "io.kubernetes.pod.name=$pod" -q | head -1)"
    pid="$(docker exec "$node" crictl inspect -o go-template --template '{{.info.pid}}' "$container")"
    note "kill $kill: SIGKILL to the api process of $pod (container ${container:0:12}, node pid $pid)"
    docker exec "$node" kill -9 "$pid" || true
  fi
  pause 60
done

note "fault cleared"
evals/gameday/faults.sh clear >>"$timeline"
wait_for_load
note "load finished"
mv "$repo_root/results/load/gameday-$name"/* "$out/"
rmdir "$repo_root/results/load/gameday-$name"

# Leases run out (15 s) and the sweeper (30 s) picks up anything left.
pause 60
note "integrity check since $start"
uv run python evals/gameday/check_integrity.py --since "$start" --out "$out/integrity.json" \
  >/dev/null && note "integrity check passed" || note "integrity check FAILED"
kubectl -n northwind get pods -o wide >"$out/pods-after.txt"
