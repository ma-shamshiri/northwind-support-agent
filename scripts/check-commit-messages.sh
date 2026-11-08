#!/bin/sh
# Runs .githooks/commit-msg against every commit message in base..head, so CI
# enforces exactly the same attribution rule as the local hook.
#
# Usage: scripts/check-commit-messages.sh <base> <head>
#   base may be empty or all zeros (first push of a branch): then every commit
#   reachable from head is checked. A base that is not in the local history
#   (for example after a force push) is treated the same way.
set -eu

base="${1-}"
head="${2:?usage: check-commit-messages.sh <base> <head>}"

repo_root=$(git rev-parse --show-toplevel)
hook="$repo_root/.githooks/commit-msg"

case "$base" in
    "" | *[!0]*) ;;
    *) base="" ;; # all zeros
esac

if [ -n "$base" ] && ! git cat-file -e "$base^{commit}" 2>/dev/null; then
    echo "Base $base not found in history; checking all commits reachable from $head."
    base=""
fi

if [ -n "$base" ]; then
    range="$base..$head"
else
    range="$head"
fi

msg_file=$(mktemp)
trap 'rm -f "$msg_file"' EXIT

count=0
failed=0
for commit in $(git rev-list "$range"); do
    git log -1 --format=%B "$commit" > "$msg_file"
    count=$((count + 1))
    if ! "$hook" "$msg_file"; then
        echo "  in commit $commit" >&2
        failed=1
    fi
done

echo "Checked $count commit message(s) in $range."
exit "$failed"
