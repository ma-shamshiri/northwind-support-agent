# Shared by the game-day scripts (sourced, not run): the background load, pauses that
# a signal interrupts at once, and the cleanup that leaves the cluster as it was.
#
# A chaos experiment must never leave a fault behind. `gameday_start` installs a trap
# on EXIT (and turns SIGINT, SIGTERM and SIGHUP into an exit), so whether the script
# finishes, fails on an error under `set -e`, or is interrupted, `gameday_cleanup`:
#   - stops the background load, the whole process group (Locust, the recorder);
#   - clears every backoffice fault rule;
#   - resumes model spending if the kill switch is paused and was not paused at the
#     start (a pause the operator made before the game day stays);
#   - moves the load test's files into the game day's folder, partial or not;
#   - records each step in the timeline.
# The script's own steps may do any of these earlier; doing them again is harmless.
#
# Expects: repo_root, out, timeline, name, and a note() function.

load_pid=""
spending_paused_at_start=""

gameday_start() {
  spending_paused_at_start="$(spending_is_paused && echo yes || echo no)"
  trap gameday_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP
}

# `sleep` in the background with `wait`: bash runs a trap only after the foreground
# command ends, so a plain `sleep 120` would delay an interruption by up to 2 minutes.
pause() {
  sleep "$1" &
  wait $!
}

# The load in a session of its own (setsid), so its process group can be stopped as one.
start_load() {
  setsid evals/load/run.sh "gameday-$name" "$@" >"$out/load-run.log" 2>&1 &
  load_pid=$!
}

wait_for_load() {
  wait "$load_pid" || true
  load_pid=""
}

spending_is_paused() {
  kubectl -n northwind exec deploy/api -- northwind-api spending status 2>/dev/null \
    | grep -q "Spending paused"
}

gameday_cleanup() {
  local status=$?
  trap - EXIT INT TERM HUP
  set +e
  if [ "$status" -ne 0 ]; then
    note "stopped early (exit status $status): cleaning up"
  fi
  if [ -n "$load_pid" ] && kill -0 "$load_pid" 2>/dev/null; then
    note "cleanup: load stopped"
    kill -TERM -- "-$load_pid" 2>/dev/null
    wait "$load_pid" 2>/dev/null
  fi
  if evals/gameday/faults.sh clear >/dev/null 2>&1; then
    note "cleanup: faults cleared"
  else
    note "cleanup: FAILED to clear faults; check with evals/gameday/faults.sh list"
  fi
  if [ "$spending_paused_at_start" = no ] && spending_is_paused; then
    kubectl -n northwind exec deploy/api -- northwind-api spending resume >/dev/null 2>&1 \
      && note "cleanup: kill switch resumed" \
      || note "cleanup: FAILED to resume spending; run northwind-api spending resume"
  fi
  if [ -d "$repo_root/results/load/gameday-$name" ]; then
    mv "$repo_root/results/load/gameday-$name"/* "$out/" 2>/dev/null
    rmdir "$repo_root/results/load/gameday-$name" 2>/dev/null
  fi
  exit "$status"
}
