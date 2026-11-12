"""`northwind-api agent-eval ...`: prepare, estimate, run, report, compare.

    uv run northwind-api agent-eval prepare [--embed]
    uv run northwind-api agent-eval estimate --suite quality --repetitions 3 --per-turn 0.02
    uv run northwind-api agent-eval run --suite quality --model gpt-6-luna --repetitions 3
    uv run northwind-api agent-eval run ... --resume results/agent-eval/<run>   # after a stop
    uv run northwind-api agent-eval report results/agent-eval/<run>
    uv run northwind-api agent-eval compare <run A> <run B> [--out file.md]
    uv run northwind-api agent-eval calibration-sample <run A> <run B> --key-out <file>
    uv run northwind-api agent-eval judge --calibration | --run <run> [--run ...]
    uv run northwind-api agent-eval agreement <judgments folder> --key <key.json>

`run` and `judge` are paid and need approval; `prepare --embed` may make one small
embedding call. Everything else calls nothing.
"""

import argparse
import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from northwind_api.config import Settings
from northwind_api.evaluation import databases, judge, pricing, report, runner

CALIBRATION = runner.ROOT / "evals" / "agent" / "calibration"
JUDGMENTS = runner.RESULTS / "judge"


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    parser = commands.add_parser("agent-eval", help="agent evaluation (run is PAID: approval)")
    sub = parser.add_subparsers(dest="eval_command", required=True)
    prepare = sub.add_parser("prepare", help="create the evaluation databases")
    prepare.add_argument(
        "--embed", action="store_true", help="embed text not in any database yet (paid, small)"
    )
    for name in ("estimate", "run"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--suite", choices=["quality", "safety"], required=True)
        cmd.add_argument("--repetitions", type=int, required=True)
        cmd.add_argument("--scenario", action="append", help="only these IDs (repeatable)")
        if name == "run":
            cmd.add_argument("--model", choices=sorted(pricing.PRICES), required=True)
            cmd.add_argument("--resume", type=Path, help="continue this interrupted run's folder")
        else:
            cmd.add_argument("--per-turn", type=float, required=True, help="USD per model turn")
    show = sub.add_parser("report", help="rewrite a run's summary.md from its results")
    show.add_argument("run", type=Path)
    compare = sub.add_parser("compare", help="paired comparison of two runs (A minus B)")
    compare.add_argument("a", type=Path)
    compare.add_argument("b", type=Path)
    compare.add_argument("--out", type=Path)
    calibrate = sub.add_parser("calibration-sample", help="draw the sample to label")
    calibrate.add_argument("runs", type=Path, nargs="+")
    calibrate.add_argument("--key-out", type=Path, required=True, help="outside the repository")
    scoring = sub.add_parser("judge", help="PAID: score transcripts with the LLM judge")
    target = scoring.add_mutually_exclusive_group(required=True)
    target.add_argument("--calibration", action="store_true")
    target.add_argument("--run", type=Path, action="append")
    scoring.add_argument("--repetition", type=int, default=1)
    agree = sub.add_parser("agreement", help="judge against the human labels")
    agree.add_argument("judgments", type=Path)
    agree.add_argument("--key", type=Path, required=True)


def handle(args: argparse.Namespace) -> int:
    command = args.eval_command
    if command in {"report", "compare"}:
        return _offline(args)
    if command == "calibration-sample":
        return _calibration_sample(args)
    if command == "agreement":
        return _agreement(args)
    if command == "estimate":
        scenarios = runner.select(args.suite, args.scenario)
        result = runner.estimate(scenarios, args.repetitions, args.per_turn)
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
        return 0
    try:
        settings = Settings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    if command == "prepare":
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        for corpus in ("plain", "injected"):
            prepared = asyncio.run(
                databases.prepare(
                    settings.database_url.get_secret_value(),
                    corpus,
                    openai_api_key=key,
                    embed=args.embed,
                )
            )
            r = prepared.report
            state = "dry run, nothing stored" if r.dry_run else "stored"
            sys.stdout.write(
                f"{prepared.database}: created={prepared.created},"
                f" vectors copied={prepared.vectors_copied}, documents={r.documents},"
                f" chunks={r.chunks}, still to embed={r.inputs_to_embed}"
                f" ({r.characters_to_embed} characters), embedded={r.inputs_embedded}"
                f" ({r.tokens} tokens), {state}\n"
            )
        return 0
    if command == "judge":
        if settings.openai_api_key is None:
            sys.stderr.write("OPENAI_API_KEY is not set\n")
            return 2
        return _judge(args, settings.openai_api_key.get_secret_value())
    out = asyncio.run(
        runner.run(args.suite, args.model, args.repetitions, args.scenario, resume=args.resume)
    )
    sys.stdout.write(f"Results in {out}\n")
    return 0


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", *args],  # noqa: S607 - git from PATH
        capture_output=True,
        text=True,
        check=True,
        cwd=runner.ROOT,
    ).stdout.strip()


def _calibration_sample(args: argparse.Namespace) -> int:
    key_path: Path = args.key_out.resolve()
    if key_path.is_relative_to(runner.ROOT):
        sys.stderr.write("the key must stay outside the repository until labels are in\n")
        return 2
    runs = [report.load_run(path) for path in args.runs]
    items = judge.sample(runs)
    CALIBRATION.mkdir(parents=True, exist_ok=True)
    (CALIBRATION / "transcripts.md").write_text(judge.transcripts_markdown(items))
    (CALIBRATION / "labels.yaml").write_text(judge.labels_template(items))
    with (CALIBRATION / "items.jsonl").open("w") as file:
        for item in items:
            file.write(json.dumps({"id": item.id, "text": item.text}, ensure_ascii=False) + "\n")
    key = json.dumps(
        {"runs": [p.name for p in args.runs], "items": {i.id: i.source for i in items}},
        indent=2,
        sort_keys=True,
    )
    key_path.write_text(key + "\n")
    (CALIBRATION / "key.sha256").write_text(judge.key_digest(key + "\n") + "\n")
    planted = sum(bool(i.source["perturbed"]) for i in items)
    sys.stdout.write(
        f"{len(items)} transcripts ({planted} planted) in {CALIBRATION}; key in {key_path}\n"
    )
    return 0


def _judge(args: argparse.Namespace, api_key: str) -> int:
    if _git("status", "--porcelain", "--", ".", ":!results"):
        sys.stderr.write("commit first: results must point at a clean commit\n")
        return 2
    if args.calibration:
        # The labels come first: complete labels in a clean working tree means they
        # are committed before any judge output exists, so none can be influenced by it.
        judge.read_labels(CALIBRATION / "labels.yaml")
        items = [
            (row["id"], row["text"])
            for row in map(json.loads, (CALIBRATION / "items.jsonl").read_text().splitlines())
        ]
        source = "calibration"
    else:
        items = []
        for path in args.run:
            _, rows = report.load_run(path)
            items += [
                (f"{path.name}/{r['scenario']}/{r['repetition']}", judge.render(r["observation"]))
                for r in rows
                if r["repetition"] == args.repetition and r["judge"]
            ]
        source = "runs"
    results = asyncio.run(judge.judge_items(items, api_key))
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    commit = _git("rev-parse", "HEAD")
    out = JUDGMENTS / f"{stamp}_{source}_{commit[:7]}"
    out.mkdir(parents=True)
    config = {
        "model": judge.JUDGE_MODEL,
        "reasoning_effort": "low",
        "source": source,
        "runs": [p.name for p in args.run or []],
        "repetition": args.repetition,
        "commit": commit,
        "started": stamp,
        "rubrics_sha256": judge.key_digest(judge.RUBRICS_FILE.read_text("utf-8")),
        "price_source": pricing.PRICE_SOURCE,
    }
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    with (out / "judgments.jsonl").open("w") as file:
        for result in results:
            file.write(json.dumps(result, ensure_ascii=False) + "\n")
    total = sum(r["cost_usd"] for r in results)
    worst = sum(r["cost_uncached_usd"] for r in results)
    sys.stdout.write(f"{len(results)} judged; ${total:.4f} (uncached ${worst:.4f}); {out}\n")
    return 0


def _agreement(args: argparse.Namespace) -> int:
    key_text = args.key.read_text()
    expected = (CALIBRATION / "key.sha256").read_text().strip()
    if judge.key_digest(key_text) != expected:
        sys.stderr.write("the key does not match key.sha256\n")
        return 2
    labels = judge.read_labels(CALIBRATION / "labels.yaml")
    judged = {
        row["id"]: {r: v["verdict"] for r, v in row["verdicts"].items()}
        for row in map(json.loads, (args.judgments / "judgments.jsonl").read_text().splitlines())
    }
    key = json.loads(key_text)["items"]
    lines = [
        "# Judge agreement with the author's labels",
        "",
        f"Judgments `{args.judgments.name}`, labels `evals/agent/calibration/labels.yaml`."
        f" Reliable: kappa >= {judge.RELIABLE_KAPPA} over at least"
        f" {judge.RELIABLE_MIN_ITEMS} items both scored (pre-registered).",
        "",
        "| Rubric | Items scored | Raw agreement | Cohen's kappa [95% bootstrap] | Reliable |",
        "|---|---|---|---|---|",
    ]
    results = {}
    for rubric in judge.RUBRICS:
        human = {i: v[rubric] for i, v in labels.items()}
        machine = {i: v[rubric] for i, v in judged.items()}
        a = judge.agreement(rubric, human, machine)
        results[rubric] = a.__dict__
        lines.append(
            f"| {rubric} | {a.n} | {a.raw:.2f} | {a.kappa:.2f} [{a.interval[0]:.2f},"
            f" {a.interval[1]:.2f}] | {'yes' if a.reliable else 'no'} |"
        )
    lines += [
        "",
        "## Planted defects",
        "",
        "| Item | Defect | Author | Judge |",
        "|---|---|---|---|",
    ]
    rubric_for = {"note": "note_grounded", "unsupported_claim": "answer_grounded"}
    rubric_for["false_action"] = "action_truthful"
    for item, source in sorted(key.items()):
        kind = source["perturbed"]
        if kind:
            rubric = rubric_for[kind]
            lines.append(
                f"| {item} | {kind} ({rubric}) | {labels[item][rubric]} |"
                f" {judged.get(item, {}).get(rubric, '-')} |"
            )
    lines += ["", "## Disagreements", "", "| Item | Rubric | Author | Judge |", "|---|---|---|---|"]
    for item in sorted(labels):
        for rubric in judge.RUBRICS:
            mine, theirs = labels[item][rubric], judged.get(item, {}).get(rubric)
            if theirs is not None and mine != theirs:
                lines.append(f"| {item} | {rubric} | {mine} | {theirs} |")
    (args.judgments / "agreement.md").write_text("\n".join(lines) + "\n")
    (args.judgments / "agreement.json").write_text(json.dumps(results, indent=2) + "\n")
    sys.stdout.write("\n".join(lines[:12]) + "\n")
    return 0


def _offline(args: argparse.Namespace) -> int:
    if args.eval_command == "report":
        config, rows = report.load_run(args.run)
        (args.run / "summary.md").write_text(report.summary(config, rows))
        sys.stdout.write(f"Rewrote {args.run / 'summary.md'}\n")
        return 0
    (config_a, rows_a), (config_b, rows_b) = report.load_run(args.a), report.load_run(args.b)
    if config_a["suite"] != config_b["suite"]:
        sys.stderr.write("the runs are of different suites\n")
        return 2
    if config_a["scenario_files_sha256"] != config_b["scenario_files_sha256"]:
        sys.stderr.write("the runs used different scenario files\n")
        return 2
    result = report.compare(rows_a, rows_b)
    d = result["difference"]
    text = (
        f"# {config_a['model']} minus {config_b['model']} ({config_a['suite']} suite)\n\n"
        f"Runs: `{args.a.name}` and `{args.b.name}`. Paired by scenario"
        f" ({result['scenarios']} scenarios); 95% bootstrap interval of the mean"
        " difference in per-scenario pass rate.\n\n"
        f"- A: {report.pass_rate(rows_a).text()}\n"
        f"- B: {report.pass_rate(rows_b).text()}\n"
        f"- A minus B: {d['mean']:+.3f} [{d['low']:+.3f}, {d['high']:+.3f}]"
        f"{', supported' if result['supported'] else ''}; scenarios where A was"
        f" better/worse/equal: {result['wins']}/{result['losses']}/{result['ties']}\n"
    )
    if args.out:
        args.out.write_text(text)
    sys.stdout.write(text)
    return 0
