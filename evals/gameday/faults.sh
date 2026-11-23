#!/usr/bin/env bash
# Backoffice fault injection in the local cluster, for the game days (docs/game-days).
#
#   evals/gameday/faults.sh set <name> '<rule JSON>'
#   evals/gameday/faults.sh list
#   evals/gameday/faults.sh clear
#
#   evals/gameday/faults.sh set slow-bookings '{"target":"appointments.book","mode":"latency","latency_ms":4000,"rate":1}'
#   evals/gameday/faults.sh set backoffice-down '{"target":"*","mode":"error","rate":1}'
#
# Needs the load-test overlay (fault injection is off otherwise; the routes are 404).
# The call runs inside the backoffice pod, which already holds BACKOFFICE_ADMIN_TOKEN:
# the token never leaves the cluster, appears on no command line and is never printed.
# Rule format: docs/development.md, "Fault injection locally".
set -euo pipefail

command="${1:?usage: $0 set <name> '<rule JSON>' | list | clear}"
case "$command" in
  set) method=PUT path="/v1/admin/faults/${2:?name}" body="${3:?rule JSON}" ;;
  list) method=GET path=/v1/admin/faults body="" ;;
  clear) method=DELETE path=/v1/admin/faults body="" ;;
  *)
    echo "usage: $0 set <name> '<rule JSON>' | list | clear" >&2
    exit 2
    ;;
esac

# The method, path and body go in as arguments; the token is read inside the pod.
kubectl --namespace northwind exec deploy/backoffice -- python -c '
import os, sys, urllib.request
method, path, body = sys.argv[1:4]
request = urllib.request.Request(
    "http://127.0.0.1:8001" + path,
    data=body.encode() or None,
    method=method,
    headers={
        "Authorization": "Bearer " + os.environ["BACKOFFICE_ADMIN_TOKEN"],
        "Content-Type": "application/json",
    },
)
with urllib.request.urlopen(request, timeout=10) as response:
    print(response.status, response.read().decode())
' "$method" "$path" "$body"
