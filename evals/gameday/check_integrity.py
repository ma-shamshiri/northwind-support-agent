"""After a game day or load test: was any side effect lost or repeated, and did every
turn end? Reads the cluster's databases through `kubectl exec`; changes nothing.

    uv run python evals/gameday/check_integrity.py --since 2026-11-22T23:30:00Z [--out f.json]

Side effects. Every demo session has its own backoffice sandbox account, so for each
account with an action request since `--since`, the appointments and credits the
backoffice created after the account's first proposal must equal, exactly, its
requests that the API marked executed: one more would be a side effect done twice,
one less one claimed but not done. Each executed request's idempotency key (uuid5 of
its ID, agent_core.actions.action_key) must also be recorded by the backoffice.

Turns. No turn since `--since` may still be running (once the load has stopped and
leases have run out), and the report counts turns taken over (attempt > 1) and failed.

Exit status 1 if any check fails, so a game day's write-up can quote it as is.
"""

import argparse
import json
import subprocess
import sys
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

NAMESPACE = "northwind"
# agent_core.actions._ACTION_KEY_NAMESPACE: the same request always has the same key.
ACTION_KEY_NAMESPACE = uuid.UUID("3b8e6f2a-41c7-4d0e-9a55-7c1f0e2d9b64")
# The backoffice rows each kind of request creates, for the given accounts.
SIDE_EFFECTS = {
    "book_appointment": "select account_id, created_at from appointments"
    " where account_id = any(:'accounts'::uuid[])",
    "issue_credit": "select account_id, created_at from credits"
    " where account_id = any(:'accounts'::uuid[])",
}


def action_key(request_id: str) -> str:
    return str(uuid.uuid5(ACTION_KEY_NAMESPACE, f"action:{request_id}"))


def query(database: str, sql: str, **variables: str) -> list[dict[str, Any]]:
    """Rows as dicts: the query is wrapped in json_agg, so psql prints one JSON value.

    Values are psql variables (`:'name'` in the SQL), which psql quotes itself; they
    reach psql as separate arguments, never through a shell.
    """
    # `sql` is always one of this file's constants; values never enter it.
    wrapped = "select coalesce(json_agg(q), '[]'::json) from (" + sql + ") q"  # noqa: S608
    settings = [f"--set={name}={value}" for name, value in variables.items()]
    result = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "kubectl",
            "--namespace",
            NAMESPACE,
            "exec",
            "--stdin",
            "postgres-0",
            "--",
            "sh",
            "-c",
            'psql -U "$POSTGRES_USER" -Atq -v ON_ERROR_STOP=1 "$@"',
            "sh",
            f"--dbname={database}",
            *settings,
        ],
        input=wrapped,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    if result.returncode != 0:
        raise SystemExit(f"query on {database} failed: {result.stderr.strip()}")
    rows: list[dict[str, Any]] = json.loads(result.stdout)
    return rows


def check(since: str, api_db: str, backoffice_db: str) -> dict[str, Any]:
    requests = query(
        api_db,
        "select id, account_id, action, status, created_at from action_requests"
        " where created_at >= :'since'::timestamptz",
        since=since,
    )
    turns = query(
        api_db,
        "select status, attempt from agent_turns where started_at >= :'since'::timestamptz",
        since=since,
    )
    accounts = sorted({r["account_id"] for r in requests})
    first_proposal: dict[str, str] = {}
    for request in requests:
        account = request["account_id"]
        if account not in first_proposal or request["created_at"] < first_proposal[account]:
            first_proposal[account] = request["created_at"]

    effects: Counter[tuple[str, str]] = Counter()
    if accounts:
        listed = "{" + ",".join(accounts) + "}"
        for action, sql in SIDE_EFFECTS.items():
            for row in query(backoffice_db, sql, accounts=listed):
                start = first_proposal[row["account_id"]]
                if datetime.fromisoformat(row["created_at"]) >= datetime.fromisoformat(start):
                    effects[(row["account_id"], action)] += 1

    executed = [r for r in requests if r["status"] == "executed"]
    expected = Counter((r["account_id"], r["action"]) for r in executed)
    repeated = {
        f"{a} {act}": n - expected[(a, act)]
        for (a, act), n in effects.items()
        if n > expected[(a, act)]
    }
    missing = {
        f"{a} {act}": n - effects[(a, act)]
        for (a, act), n in expected.items()
        if effects[(a, act)] < n
    }

    keys = [action_key(r["id"]) for r in executed]
    recorded: set[str] = set()
    if keys:
        rows = query(
            backoffice_db,
            "select key from idempotency_keys where key = any(:'keys'::text[])",
            keys="{" + ",".join(keys) + "}",
        )
        recorded = {row["key"] for row in rows}
    unrecorded = [r["id"] for r in executed if action_key(r["id"]) not in recorded]

    statuses = Counter(t["status"] for t in turns)
    return {
        "since": since,
        "action_requests": dict(Counter(r["status"] for r in requests)),
        "side_effects_found": sum(effects.values()),
        "executed_requests": len(executed),
        "repeated_side_effects": repeated,
        "missing_side_effects": missing,
        "executed_without_idempotency_record": unrecorded,
        "turns": dict(statuses),
        "turns_taken_over": sum(1 for t in turns if t["attempt"] > 1),
        "turns_still_running": statuses.get("running", 0),
        "passed": not repeated and not missing and not unrecorded and not statuses.get("running"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", required=True, help="ISO time, e.g. 2026-11-22T23:30:00Z")
    parser.add_argument("--api-db", default="northwind")
    parser.add_argument("--backoffice-db", default="northwind_backoffice")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = check(args.since, args.api_db, args.backoffice_db)
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(text + "\n")
    sys.stdout.write(text + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
