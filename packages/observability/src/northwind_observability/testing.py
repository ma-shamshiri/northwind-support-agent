"""pytest plugin: in-memory telemetry for every test process (`-p northwind_observability.testing`).

The global OpenTelemetry providers can be set only once per process, so they are
installed here, before any test creates an app; `configure_telemetry` then keeps them.
Tests read finished spans and collected metrics through the `spans` and `metrics`
fixtures. Never imported by service code.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from opentelemetry import metrics as otel_metrics
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from northwind_observability.telemetry import instrument_libraries

_EXPORTER = InMemorySpanExporter()
_READER = InMemoryMetricReader()


def pytest_configure(config: pytest.Config) -> None:
    resource = Resource.create({SERVICE_NAME: "tests"})
    tracer_provider = TracerProvider(resource=resource)
    # Simple (synchronous) processor: a span is readable as soon as it ends.
    tracer_provider.add_span_processor(SimpleSpanProcessor(_EXPORTER))
    trace.set_tracer_provider(tracer_provider)
    otel_metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[_READER]))
    instrument_libraries()


class Spans:
    """Finished spans since the test started."""

    def all(self) -> list[ReadableSpan]:
        return list(_EXPORTER.get_finished_spans())

    def named(self, name: str) -> list[ReadableSpan]:
        return [span for span in self.all() if span.name == name]

    def one(self, name: str) -> ReadableSpan:
        found = self.named(name)
        if len(found) != 1:
            names = [span.name for span in self.all()]
            raise AssertionError(f"{len(found)} spans named {name!r} among {names}")
        return found[0]

    def clear(self) -> None:
        _EXPORTER.clear()


class Metrics:
    """Metric points collected so far in this process. Counters are cumulative over
    the whole test session, so tests compare values before and after an action."""

    def points(self, name: str) -> list[Any]:
        data = _READER.get_metrics_data()
        found: list[Any] = []
        if data is None:
            return found
        for resource_metrics in data.resource_metrics:
            for scope in resource_metrics.scope_metrics:
                for metric in scope.metrics:
                    if metric.name == name:
                        found.extend(metric.data.data_points)
        return found

    def value(self, name: str, **attributes: object) -> float:
        """Sum of a counter's (or a gauge's) points whose attributes include `attributes`."""
        total = 0.0
        for point in self.points(name):
            if all(point.attributes.get(k) == v for k, v in attributes.items()):
                total += getattr(point, "value", 0) or 0
        return total

    def count(self, name: str, **attributes: object) -> int:
        """Number of recordings of a histogram whose attributes include `attributes`."""
        return sum(
            point.count
            for point in self.points(name)
            if all(point.attributes.get(k) == v for k, v in attributes.items())
        )


@pytest.fixture
def spans() -> Iterator[Spans]:
    _EXPORTER.clear()
    yield Spans()
    _EXPORTER.clear()


@pytest.fixture
def metrics() -> Metrics:
    return Metrics()
