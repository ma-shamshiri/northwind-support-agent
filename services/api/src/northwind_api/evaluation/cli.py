"""`northwind-api agent-eval ...`: prepare, estimate, run, report, compare.

    uv run northwind-api agent-eval prepare [--embed]
    uv run northwind-api agent-eval estimate --suite quality --repetitions 3 --per-turn 0.02
    uv run northwind-api agent-eval run --suite quality --model gpt-6-luna --repetitions 3
    uv run northwind-api agent-eval report results/agent-eval/<run>
    uv run northwind-api agent-eval compare <run A> <run B> [--out file.md]

`run` is paid and needs approval; `prepare --embed` may make one small embedding call
for the injected documents. Everything else calls nothing.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from northwind_api.config import Settings
from northwind_api.evaluation import databases, pricing, report, runner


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
        else:
            cmd.add_argument("--per-turn", type=float, required=True, help="USD per model turn")
    show = sub.add_parser("report", help="rewrite a run's summary.md from its results")
    show.add_argument("run", type=Path)
    compare = sub.add_parser("compare", help="paired comparison of two runs (A minus B)")
    compare.add_argument("a", type=Path)
    compare.add_argument("b", type=Path)
    compare.add_argument("--out", type=Path)


def handle(args: argparse.Namespace) -> int:
    command = args.eval_command
    if command in {"report", "compare"}:
        return _offline(args)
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
    out = asyncio.run(runner.run(args.suite, args.model, args.repetitions, args.scenario))
    sys.stdout.write(f"Results in {out}\n")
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
