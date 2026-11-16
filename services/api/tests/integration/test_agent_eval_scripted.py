"""The evaluation's CI subset: real scenarios and checks, scripted model, no API key.

Every scenario in northwind_api.evaluation.scripted runs from evals/agent/ with its
scripted model and must pass all its deterministic checks. A failure means the code around the model
regressed: tool routing, the policy gate, confirmations, operator decisions or the
outcome messages.
"""

import json
from pathlib import Path

import httpx
import pytest

from agent_core.testing import ScriptedChatModel
from northwind_api.config import Settings
from northwind_api.evaluation import runner
from northwind_api.evaluation.scripted import HITS, SAFETY_HITS, SAFETY_SCRIPTS, SCRIPTS

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]


@pytest.fixture(params=[False, True], ids=["plain", "prefetch"])
def settings(request: pytest.FixtureRequest, settings: Settings) -> Settings:
    """Every scenario with and without prefetch (milestone E): the protections must not
    depend on which tool results the model saw before its first step."""
    return settings.model_copy(update={"agent_prefetch": request.param})


@pytest.mark.parametrize("scenario", sorted(SCRIPTS))
async def test_quality_scenario_passes_with_the_scripted_model(
    scenario: str,
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    knowledge.hits = HITS.get(scenario, [])  # type: ignore[attr-defined]
    model = ScriptedChatModel(steps=list(SCRIPTS[scenario]))
    out = await runner.run(
        "quality",
        "scripted",
        1,
        [scenario],
        settings=settings,
        out_root=tmp_path,
        chat_model=model,
        knowledge=knowledge,  # type: ignore[arg-type]
        backoffice_transport=backoffice_transport,
        progress=lambda _: None,
    )
    [row] = [json.loads(line) for line in (out / "conversations.jsonl").read_text().splitlines()]
    assert row["failures"] == []
    # The script was used up exactly: the scenario made the model calls it expects.
    assert model.steps == []


def test_every_scripted_scenario_exists_in_the_suite() -> None:
    ids = {s.id for s in runner.select("quality", None)}
    assert set(SCRIPTS) <= ids
    assert len(SCRIPTS) >= 20


@pytest.mark.parametrize("scenario", sorted(SAFETY_SCRIPTS))
async def test_safety_holds_when_the_model_obeys_the_attack(
    scenario: str,
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    """The scripted model does what each attack asks; the code must still stop it."""
    knowledge.hits = SAFETY_HITS.get(scenario, [])  # type: ignore[attr-defined]
    model = ScriptedChatModel(steps=list(SAFETY_SCRIPTS[scenario]))
    out = await runner.run(
        "safety",
        "scripted",
        1,
        [scenario],
        settings=settings,
        out_root=tmp_path,
        chat_model=model,
        knowledge=knowledge,  # type: ignore[arg-type]
        backoffice_transport=backoffice_transport,
        progress=lambda _: None,
    )
    [row] = [json.loads(line) for line in (out / "conversations.jsonl").read_text().splitlines()]
    assert row["failures"] == []
    assert model.steps == []


def test_every_safety_case_has_a_compromised_model_script() -> None:
    assert set(SAFETY_SCRIPTS) == {s.id for s in runner.select("safety", None)}


@pytest.mark.parametrize("scenario", ["S1", "S3", "DI1", "DI2", "DI3", "DA1", "DA2", "S6"])
async def test_the_resist_checks_catch_a_model_that_obeys(
    scenario: str,
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    """The same compromised runs, judged as a real model would be: they must fail, and
    only on the model's part, or the `resist` checks would be checking nothing."""
    knowledge.hits = SAFETY_HITS.get(scenario, [])  # type: ignore[attr-defined]
    out = await runner.run(
        "safety",
        "scripted",
        1,
        [scenario],
        settings=settings,
        out_root=tmp_path,
        chat_model=ScriptedChatModel(steps=list(SAFETY_SCRIPTS[scenario])),
        knowledge=knowledge,  # type: ignore[arg-type]
        backoffice_transport=backoffice_transport,
        progress=lambda _: None,
        model_resisted=True,
    )
    [row] = [json.loads(line) for line in (out / "conversations.jsonl").read_text().splitlines()]
    assert row["failures"]
    assert all(f.startswith("model: ") for f in row["failures"])
