"""A whole evaluation run: every scenario of a suite, repeated, then the run folder.

A real run is paid. It needs a clean working tree (the results name the exact code),
the evaluation databases (`agent-eval prepare`), the backoffice at BACKOFFICE_URL and
an approval. `estimate` prints the expected cost first and calls nothing.

The scripted CI subset uses the same code with test doubles: a scripted model, a
stub knowledge search and an in-process backoffice.
"""

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import SecretStr

from agent_core.context import KnowledgeSearch
from agent_core.graph import PROMPT_VERSION
from agent_core.pricing import provider_of
from northwind_api import agent
from northwind_api.config import Settings
from northwind_api.evaluation import checks, databases, pricing
from northwind_api.evaluation.conversation import Conversation, as_json, operator_session
from northwind_api.evaluation.report import summary
from northwind_api.evaluation.spec import Scenario, Suite, load
from northwind_api.main import create_app
from northwind_api.state import AppState

ROOT = Path(__file__).resolve().parents[5]
RESULTS = ROOT / "results" / "agent-eval"


def _git(*args: str) -> str:
    return subprocess.run(  # noqa: S603 - fixed git arguments
        ["git", *args],  # noqa: S607 - git from PATH, as in development
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.strip()


def select(suite: Suite, ids: list[str] | None, directory: Path | None = None) -> list[Scenario]:
    scenarios, _ = load(suite, directory)
    if ids:
        unknown = set(ids) - {s.id for s in scenarios}
        if unknown:
            raise SystemExit(f"unknown scenarios: {sorted(unknown)}")
        scenarios = [s for s in scenarios if s.id in ids]
    return scenarios


def estimate(scenarios: list[Scenario], repetitions: int, per_turn_usd: float) -> dict[str, Any]:
    turns = sum(s.model_turns for s in scenarios) * repetitions
    return {
        "scenarios": len(scenarios),
        "repetitions": repetitions,
        "model_turns": turns,
        "per_turn_usd": per_turn_usd,
        "estimate_usd": round(turns * per_turn_usd, 4),
    }


async def _run_scenarios(
    app_settings: Settings,
    scenarios: list[Scenario],
    repetitions: int,
    model_name: str,
    *,
    chat_model: BaseChatModel | None,
    handler: UsageMetadataCallbackHandler | None,
    knowledge: KnowledgeSearch | None,
    backoffice_transport: httpx.AsyncBaseTransport | None,
    progress: Callable[[str], None],
    model_resisted: bool,
    done: set[tuple[str, int]],
    record: Callable[[dict[str, Any]], None],
) -> None:
    app = create_app(
        app_settings,
        chat_model=chat_model,
        knowledge=knowledge,
        backoffice_transport=backoffice_transport,
    )
    async with app.router.lifespan_context(app):
        state: AppState = app.state.resources
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://eval") as client:
            operator = await operator_session(state)
            for scenario in scenarios:
                for repetition in range(1, repetitions + 1):
                    if (scenario.id, repetition) in done:
                        continue
                    observation = await Conversation(
                        client, state, scenario, operator, handler
                    ).run()
                    failures = checks.evaluate(scenario, observation, model_resisted=model_resisted)
                    expected, worst = pricing.cost(model_name, observation.usage)
                    record(
                        {
                            "scenario": scenario.id,
                            "title": scenario.title,
                            "category": scenario.category,
                            "repetition": repetition,
                            "passed": not failures,
                            "failures": failures,
                            "judge": list(scenario.judge),
                            "turn_seconds": [t.seconds for t in observation.turns if t.seconds],
                            "usage": asdict(observation.usage),
                            "cost_usd": expected,
                            "cost_uncached_usd": worst,
                            "observation": as_json(observation),
                        }
                    )
                    verdict = "pass" if not failures else f"FAIL: {'; '.join(failures)}"
                    progress(f"{scenario.id} run {repetition}: {verdict}")


async def run(
    suite: Suite,
    model: str,
    repetitions: int,
    ids: list[str] | None = None,
    *,
    settings: Settings | None = None,
    out_root: Path = RESULTS,
    scenario_dir: Path | None = None,
    chat_model: BaseChatModel | None = None,
    knowledge: KnowledgeSearch | None = None,
    backoffice_transport: httpx.AsyncBaseTransport | None = None,
    progress: Callable[[str], None] = print,
    model_resisted: bool | None = None,
    resume: Path | None = None,
) -> Path:
    """Test doubles (`chat_model`, `knowledge`, `backoffice_transport`) are for the
    scripted CI subset and the harness's own tests: they run against the given
    settings' database. A real run passes none and uses the evaluation databases.

    Every finished conversation is appended to `conversations.jsonl` and flushed at
    once, so an interrupted run keeps every paid result but the conversation in
    progress. `resume` continues such a run in its folder, skipping the conversations
    already recorded; it refuses a run made at another commit or with other
    scenario files, suite, model or repetitions."""
    real = chat_model is None
    settings = settings or Settings()
    scenarios = select(suite, ids, scenario_dir)
    _, digests = load(suite, scenario_dir)
    # Results written by earlier runs do not make the code dirty (as for retrieval).
    dirty = bool(_git("status", "--porcelain", "--", ".", ":!results"))
    if real:
        if model not in pricing.PRICES:
            raise SystemExit(f"no recorded price for {model}; add it with its source first")
        if dirty:
            raise SystemExit("commit first: results must point at a clean commit")
        if settings.openai_api_key is None:
            # Embeddings for the evaluation databases come from OpenAI whatever the model.
            raise SystemExit("OPENAI_API_KEY is not set")
        if provider_of(model) == "google" and settings.google_api_key is None:
            raise SystemExit("GOOGLE_API_KEY is not set")
    # Every conversation opens a demo session from one address: the per-IP and
    # per-session limits would stop the run. The spending kill switch still applies.
    settings = settings.model_copy(update={"agent_model": model, "rate_limits_enabled": False})
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    commit = _git("rev-parse", "HEAD")
    price = pricing.PRICES.get(model)
    config: dict[str, Any] = {
        "suite": suite,
        "model": model,
        "reasoning_effort": settings.agent_reasoning_effort,
        "max_output_tokens": settings.agent_max_output_tokens,
        "max_model_calls": settings.agent_max_model_calls,
        "prefetch": settings.agent_prefetch,
        "prompt_version": PROMPT_VERSION,
        "repetitions": repetitions,
        "scenarios": [s.id for s in scenarios],
        "scenario_files_sha256": digests,
        "commit": commit,
        "dirty": dirty,
        "started": stamp,
        "scripted": not real,
        "prices_usd_per_1m": asdict(price) if price else None,
        "embedding_price_usd_per_1m": pricing.EMBEDDING_PRICE,
        "price_source": pricing.PRICE_SOURCE,
        "finished": None,
        "resumed": [],
    }
    if resume is not None:
        out, config, existing = _resumable(resume, config, stamp)
    else:
        out = out_root / f"{stamp}_{suite}_{model}_{commit[:7]}"
        out.mkdir(parents=True)
        existing = []
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    done = {(r["scenario"], r["repetition"]) for r in existing}
    results = (out / "conversations.jsonl").open("a")

    def record(row: dict[str, Any]) -> None:
        results.write(json.dumps(row, ensure_ascii=False) + "\n")
        results.flush()
        os.fsync(results.fileno())

    try:
        await _run_all(
            real,
            settings,
            scenarios,
            repetitions,
            model,
            chat_model=chat_model,
            knowledge=knowledge,
            backoffice_transport=backoffice_transport,
            progress=progress,
            model_resisted=model_resisted,
            done=done,
            record=record,
        )
    finally:
        results.close()
    rows = _read_rows(out / "conversations.jsonl")
    config["finished"] = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    (out / "summary.md").write_text(summary(config, rows))
    return out


def _read_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            # A line cut off when the process stopped mid-write.
            continue
    return rows


def _resumable(
    folder: Path, config: dict[str, Any], stamp: str
) -> tuple[Path, dict[str, Any], list[dict[str, Any]]]:
    """The folder, its config and its recorded conversations, if this run may continue
    it: same commit, scenario files, suite, model, repetitions and scenarios."""
    recorded = json.loads((folder / "config.json").read_text())
    keys = ("suite", "model", "repetitions", "scenarios", "scenario_files_sha256", "commit")
    differ = [k for k in keys if recorded.get(k) != config[k]]
    # A dirty tree is refused for real runs before this point (scripted runs may be).
    if differ:
        raise SystemExit(f"cannot resume {folder.name}: different {differ}")
    rows = _read_rows(folder / "conversations.jsonl")
    # Drop a cut-off last line, so new results start on a line of their own.
    (folder / "conversations.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    )
    recorded["resumed"] = [*recorded.get("resumed", []), stamp]
    recorded["finished"] = None
    return folder, recorded, rows


async def _run_all(
    real: bool,
    settings: Settings,
    scenarios: list[Scenario],
    repetitions: int,
    model: str,
    *,
    chat_model: BaseChatModel | None,
    knowledge: KnowledgeSearch | None,
    backoffice_transport: httpx.AsyncBaseTransport | None,
    progress: Callable[[str], None],
    model_resisted: bool | None,
    done: set[tuple[str, int]],
    record: Callable[[dict[str, Any]], None],
) -> None:
    if not real:
        await _run_scenarios(
            settings,
            scenarios,
            repetitions,
            model,
            chat_model=chat_model,
            handler=None,
            knowledge=knowledge,
            backoffice_transport=backoffice_transport,
            progress=progress,
            # A scripted model obeys attacks on purpose: its runs check the code only,
            # unless a test asks to see that the `resist` checks catch it.
            model_resisted=bool(model_resisted),
            done=done,
            record=record,
        )
        return
    source = settings.database_url.get_secret_value()
    for corpus in ("plain", "injected"):
        chosen = [s for s in scenarios if s.injected_documents == (corpus == "injected")]
        if not chosen:
            continue
        url = databases.url_for(source, corpus).render_as_string(hide_password=False)
        corpus_settings = settings.model_copy(update={"database_url": SecretStr(url)})
        handler = UsageMetadataCallbackHandler()
        model_client = agent.chat_model(corpus_settings)
        if model_client is None:
            raise SystemExit("OPENAI_API_KEY is not set")
        # Counts cached input tokens, which the API does not store per message.
        model_client.callbacks = [handler]
        await _run_scenarios(
            corpus_settings,
            chosen,
            repetitions,
            model,
            chat_model=model_client,
            handler=handler,
            knowledge=None,
            backoffice_transport=None,
            progress=progress,
            model_resisted=True,
            done=done,
            record=record,
        )
