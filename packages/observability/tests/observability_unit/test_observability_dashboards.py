"""Dashboards and alert rules refer only to metrics that exist.

A renamed metric would otherwise leave a panel or an alert silently empty: an alert
on a metric that no longer exists never fires.
"""

import json
import re
from pathlib import Path

import pytest
from opentelemetry.metrics import Counter, Histogram, UpDownCounter

from northwind_observability import metrics

ROOT = Path(__file__).resolve().parents[4]
DEPLOY = ROOT / "deploy" / "observability"

# Recorded by libraries, not defined in metrics.py: FastAPI's server metrics and the
# httpx transport's client metrics.
LIBRARY_METRICS = {
    "http_server_request_duration_seconds",
    "http_server_active_requests",
    "http_client_duration_milliseconds",
}
UNIT_SUFFIXES = {"s": "_seconds", "ms": "_milliseconds"}
HISTOGRAM_PARTS = ("_bucket", "_count", "_sum")


def _attribute(instrument: object, name: str) -> str:
    # SDK instruments expose `name` and `unit`; API proxies (no provider) only `_name`.
    if hasattr(instrument, name):
        return str(getattr(instrument, name))
    return str(getattr(instrument, f"_{name}"))


def _prometheus_names() -> set[str]:
    names = set(LIBRARY_METRICS)
    names.update(gauge.replace(".", "_") for gauge in metrics.OBSERVABLE_GAUGES)
    for value in vars(metrics).values():
        if not isinstance(value, Counter | Histogram | UpDownCounter):
            continue
        base = _attribute(value, "name").replace(".", "_")
        base += UNIT_SUFFIXES.get(_attribute(value, "unit"), "")
        names.add(f"{base}_total" if isinstance(value, Counter) else base)
    return names


def _referenced(text: str) -> set[str]:
    # Label names appear in grouping clauses and selectors; remove both first.
    text = re.sub(r"\b(?:by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", "", text)
    text = re.sub(r"\{[^}]*\}", "{}", text)
    # Metric names in PromQL: lowercase words with underscores, directly followed by
    # a selector, a range or the end of an expression.
    found = set(re.findall(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\s*(?=[{\[)])", text))
    stripped = set()
    for name in found:
        for part in HISTOGRAM_PARTS:
            if name.endswith(part):
                name = name.removesuffix(part)
        stripped.add(name)
    return stripped


def _sources() -> list[Path]:
    return sorted([*DEPLOY.glob("rules/*.yml"), *DEPLOY.glob("grafana/dashboards/*.json")])


def test_there_is_something_to_check() -> None:
    assert len(_sources()) >= 4


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.name)
def test_every_metric_referenced_exists(path: Path) -> None:
    known = _prometheus_names()
    text = path.read_text()
    if path.suffix == ".json":
        dashboard = json.loads(text)
        text = "\n".join(
            target["expr"] for panel in dashboard["panels"] for target in panel.get("targets", [])
        )
    referenced = _referenced(text)
    unknown = sorted(name for name in referenced if name not in known)
    assert not unknown, f"{path.name} refers to unknown metrics: {unknown}"
    assert referenced
