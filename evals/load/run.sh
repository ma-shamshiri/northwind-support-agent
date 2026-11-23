#!/usr/bin/env bash
# One load-test run (evals/load/criteria.md): the recorder and Locust side by side,
# into results/load/<name>/, then the report.
#
#   evals/load/run.sh <name> [stages] [stage seconds]
#   evals/load/run.sh 2026-11-23-capacity                 # 5,10,20,40,80 users, 180 s each
#   evals/load/run.sh 2026-11-23-gameday-1 20 900         # a constant load for a game day
#
# Needs the cluster deployed with the load-test overlay (deploy/k8s/deploy.sh
# local-loadtest) and `uv sync --group load`. Free: Locust refuses to start unless the
# API is in scripted demo mode.
set -euo pipefail

name="${1:?usage: $0 <name> [stages] [stage seconds]}"
stages="${2:-5,10,20,40,80}"
stage_seconds="${3:-180}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
out="$repo_root/results/load/$name"
api=http://api.northwind.localhost:8080

if [ -e "$out" ]; then
  echo "$out exists; pick another name" >&2
  exit 2
fi
mkdir -p "$out"
cd "$repo_root"

total=$(python3 -c "print(len('$stages'.split(',')) * $stage_seconds)")
python3 - "$out/run.json" "$stages" "$stage_seconds" <<'EOF'
import json, subprocess, sys, time
path, stages, seconds = sys.argv[1], sys.argv[2], float(sys.argv[3])
git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()
json.dump(
    {
        "started_at": round(time.time(), 3),
        "stages": [int(n) for n in stages.split(",")],
        "stage_seconds": seconds,
        "commit": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "overlay": "local-loadtest",
        "images": subprocess.run(
            ["kubectl", "-n", "northwind", "get", "deploy", "-o",
             "jsonpath={range .items[*]}{.metadata.name}={.spec.template.spec.containers[0].image} {end}"],
            capture_output=True, text=True).stdout.split(),
    },
    open(path, "w"), indent=2,
)
open(path, "a").write("\n")
EOF

# The recorder runs a little past the test, to see the autoscaler scale back.
uv run python evals/load/record.py --out "$out/cluster.jsonl" --seconds "$((total + 120))" &
recorder=$!
LOAD_LOG="$out/turns.jsonl" LOAD_STAGES="$stages" LOAD_STAGE_SECONDS="$stage_seconds" \
  uv run --group load locust -f evals/load/locustfile.py --headless --host "$api" \
  --csv "$out/locust" --only-summary --loglevel WARNING \
  >"$out/locust.log" 2>&1 || echo "locust exited with $?" >>"$out/locust.log"
wait "$recorder" || true
uv run python evals/load/report.py "$out"
