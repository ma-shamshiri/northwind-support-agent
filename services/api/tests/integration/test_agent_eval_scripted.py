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
from northwind_api.evaluation.scripted import HITS, SCRIPTS

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]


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
