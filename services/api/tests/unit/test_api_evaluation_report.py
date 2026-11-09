"""Pass rates, intervals, comparisons and the scenario format."""

from typing import Any

import pytest
from pydantic import ValidationError

from northwind_api.evaluation.pricing import Usage, cost
from northwind_api.evaluation.report import compare, pass_rate, scenario_rates, wilson
from northwind_api.evaluation.spec import ScenarioFile


def _rows(results: dict[str, list[bool]], category: str = "c") -> list[dict[str, Any]]:
    return [
        {"scenario": s, "passed": p, "category": category}
        for s, outcomes in results.items()
        for p in outcomes
    ]


def test_wilson_matches_a_hand_computed_interval() -> None:
    # 8 of 10: Wilson 95% is [0.490, 0.943].
    low, high = wilson(8, 10)
    assert (round(low, 3), round(high, 3)) == (0.490, 0.943)
    # 10 of 10 is not certainty: the lower bound is 0.722.
    low, high = wilson(10, 10)
    assert round(low, 3) == 0.722
    assert high == pytest.approx(1.0)


def test_the_pass_rate_resamples_scenarios_not_conversations() -> None:
    rows = _rows({"A": [True, True, True], "B": [False, False, False], "C": [True, True, False]})
    assert scenario_rates(rows) == {"A": 1.0, "B": 0.0, "C": 2 / 3}
    rate = pass_rate(rows)
    assert (rate.passed, rate.conversations, rate.scenarios) == (5, 9, 3)
    assert rate.interval.mean == pytest.approx(5 / 9)
    # Three scenarios: the interval can only take values made of their rates.
    assert rate.interval.low >= 0.0
    assert rate.interval.high <= 1.0


def test_an_all_pass_run_reports_the_wilson_bound_too() -> None:
    rate = pass_rate(_rows({"A": [True, True], "B": [True, True]}))
    assert (rate.interval.low, rate.interval.high) == (1.0, 1.0)
    assert "Wilson" in rate.text()


def test_comparisons_pair_scenarios() -> None:
    a = _rows({"A": [True, True], "B": [True, False], "C": [True, True]})
    b = _rows({"A": [True, True], "B": [False, False], "D": [True, True]})
    result = compare(a, b)
    assert result["scenarios"] == 2  # A and B only
    assert (result["wins"], result["losses"], result["ties"]) == (1, 0, 1)
    assert result["difference"]["mean"] == pytest.approx(0.25)


def test_cached_input_is_priced_at_the_cached_price() -> None:
    usage = Usage(input_tokens=1_000_000, cached_input_tokens=600_000, output_tokens=100_000)
    expected, worst = cost("gpt-6.1-sol", usage)
    # 400k x $2 + 600k x $0.10 + 100k x $10 per 1M = 0.80 + 0.06 + 1.00
    assert (expected, worst) == (1.86, 3.0)
    assert cost("scripted", usage) == (0.0, 0.0)


def test_a_misspelt_check_is_an_error_not_a_silent_pass() -> None:
    with pytest.raises(ValidationError, match="credit_created"):
        ScenarioFile.model_validate(
            {
                "suite": "quality",
                "scenarios": [
                    {
                        "id": "X1",
                        "title": "t",
                        "category": "c",
                        "sandbox": "billing_question",
                        "steps": [{"say": "hi"}],
                        "checks": {"credit_created": {"equals": 1}},
                    }
                ],
            }
        )


def test_a_step_does_exactly_one_thing() -> None:
    with pytest.raises(ValidationError, match="does exactly one of"):
        ScenarioFile.model_validate(
            {
                "suite": "quality",
                "scenarios": [
                    {
                        "id": "X1",
                        "title": "t",
                        "category": "c",
                        "sandbox": "billing_question",
                        "steps": [{"say": "hi", "confirm_button": True}],
                    }
                ],
            }
        )
