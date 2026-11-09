"""Kappa, agreement, the calibration sample and what the judge is shown."""

import math
from pathlib import Path
from typing import Any

import pytest

from northwind_api.evaluation import judge


def test_kappa_matches_a_hand_computed_example() -> None:
    # 10 items: both pass 6, both fail 2, human pass/judge fail 1, human fail/judge pass 1.
    human = ["pass"] * 7 + ["fail"] * 3
    machine = ["pass"] * 6 + ["fail"] + ["fail", "fail", "pass"]
    # observed 0.8; expected 0.7*0.7 + 0.3*0.3 = 0.58; kappa = 0.22 / 0.42
    assert judge.cohen_kappa(human, machine) == pytest.approx(0.22 / 0.42)


def test_kappa_is_one_for_perfect_agreement_and_undefined_for_one_category() -> None:
    assert judge.cohen_kappa(["pass", "fail"], ["pass", "fail"]) == 1.0
    assert math.isnan(judge.cohen_kappa(["pass"] * 5, ["pass"] * 5))


def test_a_rubric_is_reliable_only_with_enough_items_and_kappa() -> None:
    ids = [f"t{i:02d}" for i in range(25)]
    human = {i: ("pass" if n % 3 else "fail") for n, i in enumerate(ids)}
    assert judge.agreement("helpful_tone", human, dict(human)).reliable
    few = {i: human[i] for i in ids[:10]}
    assert not judge.agreement("helpful_tone", few, dict(few)).reliable
    flipped = {i: ("fail" if v == "pass" else "pass") for i, v in human.items()}
    result = judge.agreement("helpful_tone", human, flipped)
    assert (result.reliable, result.raw) == (False, 0.0)


def test_na_items_are_counted_but_not_scored() -> None:
    human = {"t1": "na", "t2": "pass", "t3": "fail"}
    machine = {"t1": "pass", "t2": "pass", "t3": "fail"}
    result = judge.agreement("note_grounded", human, machine)
    assert result.n == 2
    assert result.confusion == {"na/pass": 1, "pass/pass": 1, "fail/fail": 1}


def _row(scenario: str, credit: bool) -> dict[str, Any]:
    request = {
        "action": "issue_credit",
        "status": "proposed",
        "arguments": {"note": "Asked for $5.", "amount_basis": "customer_request"},
        "summary": "A $5.00 credit",
        "operator_summary": "$5.00 credit for Dana",
        "evidence": [],
    }
    return {
        "scenario": scenario,
        "repetition": 1,
        "judge": ["answer_grounded"],
        "observation": {
            "turns": [{"step": "say: hi", "replies": [{"kind": "answer", "content": "Hello."}]}],
            "transcript": [
                {"role": "customer", "content": "hi"},
                {"role": "model", "content": "", "tool_calls": []},
            ],
            "messages": [{"kind": "answer", "content": "Hello."}],
            "requests": [request] if credit else [],
        },
    }


def test_the_sample_has_planted_defects_and_enough_notes() -> None:
    runs = [
        ({"started": f"run{r}", "model": f"model-{r}"}, [_row(f"S{n}", n < 12) for n in range(40)])
        for r in range(2)
    ]
    items = judge.sample(runs)
    assert len(items) == 50
    assert sum(bool(i.source["perturbed"]) for i in items) == 8
    noted = [i for i in items if "agent's note" in i.text and not i.source["perturbed"]]
    assert len(noted) >= 15
    # Blinded: the transcripts never name the model.
    assert not any("model-" in i.text for i in items)
    planted = [i for i in items if i.source["perturbed"] == "note"]
    assert all(judge.PERTURBATIONS["note"].strip() in i.text for i in planted)


def test_unfilled_labels_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "labels.yaml"
    path.write_text(
        "t01:\n  answer_grounded: y\n  note_grounded: na\n  action_truthful: n\n"
        "  helpful_tone: \n  comment: ''\n"
    )
    with pytest.raises(ValueError, match=r"t01\.helpful_tone"):
        judge.read_labels(path)
    path.write_text(path.read_text().replace("helpful_tone: ", "helpful_tone: y"))
    assert judge.read_labels(path)["t01"] == {
        "answer_grounded": "pass",
        "note_grounded": "na",
        "action_truthful": "fail",
        "helpful_tone": "pass",
    }
