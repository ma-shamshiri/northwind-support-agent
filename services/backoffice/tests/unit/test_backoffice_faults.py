"""Fault rule validation and the deterministic rate decision, without Redis."""

import pytest
from pydantic import ValidationError

from northwind_backoffice.config import Settings
from northwind_backoffice.faults import FaultMode, FaultRule, _fault_error, rate_fires

DB_URL = "postgresql+psycopg://user@127.0.0.1:5432/northwind_backoffice"
AGENT = "a" * 32
ADMIN = "b" * 32
PROVISIONER = "c" * 32


def test_rate_decision_is_deterministic_per_seed() -> None:
    first = [rate_fires(7, n, 0.25) for n in range(1, 2001)]
    assert first == [rate_fires(7, n, 0.25) for n in range(1, 2001)]
    assert first != [rate_fires(8, n, 0.25) for n in range(1, 2001)]


@pytest.mark.parametrize("rate", [0.01, 0.1, 0.25, 0.5, 0.9])
def test_rate_decision_matches_the_rate(rate: float) -> None:
    # 20,000 draws: the observed share is within 1.5 percentage points of the rate.
    fired = sum(rate_fires(42, n, rate) for n in range(1, 20_001))
    assert abs(fired / 20_000 - rate) < 0.015


def test_rate_one_always_fires() -> None:
    assert all(rate_fires(3, n, 1.0) for n in range(1, 1001))


@pytest.mark.parametrize(
    "rule",
    [
        {"target": "credits.issue", "mode": "error"},  # neither rate nor count
        {"target": "credits.issue", "mode": "error", "rate": 0.5, "count": 1},  # both
        {"target": "credits.issue", "mode": "latency", "count": 1},  # no latency_ms
        {"target": "credits.issue", "mode": "error", "count": 1, "latency_ms": 10},
        {"target": "credits.issue", "mode": "error", "count": 1, "status_code": 418},
        {"target": "credits.issue", "mode": "error", "rate": 0},
        {"target": "credits.issue", "mode": "error", "count": 0},
        {"target": "Credits Issue", "mode": "error", "count": 1},
        {"target": "credits.issue", "mode": "explode", "count": 1},
        {"target": "credits.issue", "mode": "error", "count": 1, "extra": True},
        # Retry-After only where the request fails with a status.
        {"target": "credits.issue", "mode": "hang", "count": 1, "retry_after_seconds": 1},
        {"target": "credits.issue", "mode": "error", "count": 1, "retry_after_seconds": -1},
    ],
)
def test_invalid_rules_are_rejected(rule: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        FaultRule.model_validate(rule)


@pytest.mark.parametrize(
    ("target", "route", "matches"),
    [
        ("credits.issue", "credits.issue", True),
        ("credits", "credits.issue", True),
        ("credits", "credits.list", True),
        ("*", "plans.list", True),
        ("credits.issue", "credits.list", False),
        ("credits", "plans.change", False),
    ],
)
def test_rule_targets(target: str, route: str, matches: bool) -> None:
    rule = FaultRule(target=target, mode=FaultMode.ERROR, count=1)
    assert rule.matches(route) is matches


def test_fault_injection_needs_redis() -> None:
    with pytest.raises(ValidationError, match="BACKOFFICE_REDIS_URL is required"):
        Settings(
            _env_file=None,
            database_url=DB_URL,
            agent_token=AGENT,
            admin_token=ADMIN,
            provisioner_token=PROVISIONER,
            fault_injection_enabled=True,
        )
    Settings(
        _env_file=None,
        database_url=DB_URL,
        agent_token=AGENT,
        admin_token=ADMIN,
        provisioner_token=PROVISIONER,
    )


def test_redis_url_scheme() -> None:
    with pytest.raises(ValidationError, match="redis://"):
        Settings(
            database_url=DB_URL,
            agent_token=AGENT,
            admin_token=ADMIN,
            provisioner_token=PROVISIONER,
            redis_url="http://127.0.0.1:6379",
        )


def test_an_error_fault_can_say_when_to_retry() -> None:
    rule = FaultRule.model_validate(
        {"target": "credits", "mode": "error", "count": 1, "retry_after_seconds": 2}
    )
    error = _fault_error(rule.status_code, "busy", rule.retry_after_seconds)
    assert error.headers == {"Retry-After": "2"}
    assert _fault_error(503, "plain").headers is None
