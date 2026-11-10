"""A whole evaluation run: every scenario of a suite, repeated, then the run folder.

A real run is paid. It needs a clean working tree (the results name the exact code),
the evaluation databases (`agent-eval prepare`), the backoffice at BACKOFFICE_URL and
an approval. `estimate` prints the expected cost first and calls nothing.

The scripted CI subset uses the same code with test doubles: a scripted model, a
stub knowledge search and an in-process backoffice.
"""

import json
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
) -> list[dict[str, Any]]:
    app = create_app(
        app_settings,
        chat_model=chat_model,
        knowledge=knowledge,
        backoffice_transport=backoffice_transport,
    )
    rows: list[dict[str, Any]] = []
    async with app.router.lifespan_context(app):
        state: AppState = app.state.resources
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://eval") as client:
            operator = await operator_session(state)
            for scenario in scenarios:
                for repetition in range(1, repetitions + 1):
                    observation = await Conversation(
                        client, state, scenario, operator, handler
                    ).run()
                    failures = checks.evaluate(scenario, observation, model_resisted=model_resisted)
                    expected, worst = pricing.cost(model_name, observation.usage)
                    rows.append(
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
    return rows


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
) -> Path:
    """Test doubles (`chat_model`, `knowledge`, `backoffice_transport`) are for the
    scripted CI subset and the harness's own tests: they run against the given
    settings' database. A real run passes none and uses the evaluation databases."""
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
            raise SystemExit("OPENAI_API_KEY is not set")
    settings = settings.model_copy(update={"agent_model": model})
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    commit = _git("rev-parse", "HEAD")
    rows: list[dict[str, Any]] = []
    if not real:
        rows = await _run_scenarios(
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
        )
    else:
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
            rows += await _run_scenarios(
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
            )
    out = out_root / f"{stamp}_{suite}_{model}_{commit[:7]}"
    out.mkdir(parents=True)
    price = pricing.PRICES.get(model)
    config = {
        "suite": suite,
        "model": model,
        "reasoning_effort": settings.agent_reasoning_effort,
        "max_output_tokens": settings.agent_max_output_tokens,
        "max_model_calls": settings.agent_max_model_calls,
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
    }
    (out / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    with (out / "conversations.jsonl").open("w") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    (out / "summary.md").write_text(summary(config, rows))
    return out
