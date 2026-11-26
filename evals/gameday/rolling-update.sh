#!/usr/bin/env bash
# Game day 3 (docs/game-days/README.md): a rolling update of the API and the worker to
# another commit's images during active conversations, then a rollback of both, under
# 20 customers.
#
#   evals/gameday/rolling-update.sh <name> <new image tag>
#   e.g. evals/gameday/rolling-update.sh 2026-11-26-rolling-update 1a2b3c4d5e6f
#
# The cluster runs one commit's images (deploy/k8s/deploy.sh); the new tag is another
# commit's, already imported (deploy/k8s/cluster.sh images at that commit). The
# rollback must bring back the first commit's image, which images.txt records for
# every pod before, after the update and after the undo.
#
# Writes results/gamedays/<name>/: the load test's files, timeline.md (every action
# with its UTC time), rollout.txt, images.txt and integrity.json. Free: scripted demo
# mode.
set -euo pipefail

name="${1:?usage: $0 <name> <new image tag>}"
new_tag="${2:?usage: $0 <name> <new image tag>}"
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

# Each running API and worker pod with its image tag and the image's digest, so the
# rollback is checked by digest, not by name.
record_images() {
  {
    echo "## $1"
    kubectl -n northwind get pods -l 'app.kubernetes.io/name in (api,worker)' -o \
      jsonpath='{range .items[?(@.status.containerStatuses[0].state.running)]}{.metadata.name}{"  "}{.spec.containers[0].image}{"  "}{.status.containerStatuses[0].imageID}{"\n"}{end}'
    echo
  } >>"$out/images.txt"
}

for deployment in api worker; do
  if ! docker exec k3d-northwind-server-0 crictl inspecti \
    "docker.io/library/northwind-$deployment:$new_tag" >/dev/null 2>&1; then
    echo "northwind-$deployment:$new_tag is not in the cluster." >&2
    exit 2
  fi
done

start="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf "# Timeline (UTC), game day %s\n\n" "$name" >"$timeline"
: >"$out/images.txt"
kubectl -n northwind rollout history deployment/api >"$out/rollout.txt"
record_images "Before the update"
note "load started: 20 customers for 480 s (evals/load/run.sh)"
gameday_start
start_load 20 480

pause 60
note "rolling update to $new_tag: kubectl set image deployment/api deployment/worker"
kubectl -n northwind set image deployment/api "api=northwind-api:$new_tag" >>"$timeline"
kubectl -n northwind set image deployment/worker "worker=northwind-worker:$new_tag" >>"$timeline"
kubectl -n northwind rollout status deployment/api --timeout=300s >/dev/null
kubectl -n northwind rollout status deployment/worker --timeout=300s >/dev/null
note "rolling update complete"
# Old pods may still be draining; record once only new ones run.
pause 50
record_images "After the update to $new_tag"

pause 70
note "rollback: kubectl rollout undo deployment/api deployment/worker"
kubectl -n northwind rollout undo deployment/api >>"$timeline"
kubectl -n northwind rollout undo deployment/worker >>"$timeline"
kubectl -n northwind rollout status deployment/api --timeout=300s >/dev/null
kubectl -n northwind rollout status deployment/worker --timeout=300s >/dev/null
note "rollback complete"
pause 50
record_images "After the undo"
{
  echo
  echo "After the update and the undo:"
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
