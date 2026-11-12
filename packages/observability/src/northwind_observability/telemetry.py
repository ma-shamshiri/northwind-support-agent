"""OpenTelemetry setup: one tracer provider and one meter provider per process.

OpenTelemetry (OTel) is a vendor-neutral standard for traces (a tree of timed spans
per request) and metrics (counters, gauges, histograms). Code records them through the
OTel API; this module decides where they go. With an OTLP endpoint (the OpenTelemetry
Collector of the local stack, `compose.yaml` profile `observability`), spans and
metrics are exported over OTLP/HTTP. Without one, they are recorded and dropped, so a
service never needs the stack to run.

The global providers can be set only once per process. Tests install their own
in-memory providers first; `configure_telemetry` then keeps them.
"""

import logging
from typing import TYPE_CHECKING

from opentelemetry import context, metrics, propagate, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

if TYPE_CHECKING:
    # Only for the type: the worker uses this module without FastAPI.
    from fastapi.telemetry import TelemetryConfig

logger = logging.getLogger(__name__)

# FastAPI's built-in OpenTelemetry support (FastAPI(telemetry=...)): a server span per
# request (continuing the caller's trace from `traceparent`) and the HTTP server
# metrics, with the route template as `http.route`. Off: spans for every dependency and
# serialization step (noise in a turn's trace), and OpenTelemetry log records of
# validation errors and exceptions, which include the rejected input values.
TELEMETRY: "TelemetryConfig" = {"operation_spans": False, "logs": False}

# Metrics are pushed to the collector this often; Prometheus scrapes the collector.
METRIC_EXPORT_INTERVAL_MILLIS = 10_000
# A stopped collector must not hold up shutdown for the exporter default of 10 s per try.
EXPORT_TIMEOUT_SECONDS = 5.0


def build_providers(
    service: str, version: str, otlp_endpoint: str | None
) -> tuple[TracerProvider, MeterProvider]:
    """Providers for `service`, exporting to `otlp_endpoint` (base URL) when given."""
    resource = Resource.create({SERVICE_NAME: service, SERVICE_VERSION: version})
    tracer_provider = TracerProvider(resource=resource)
    readers = []
    if otlp_endpoint:
        base = otlp_endpoint.rstrip("/")
        tracer_provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=f"{base}/v1/traces", timeout=EXPORT_TIMEOUT_SECONDS)
            )
        )
        readers.append(
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{base}/v1/metrics", timeout=EXPORT_TIMEOUT_SECONDS),
                export_interval_millis=METRIC_EXPORT_INTERVAL_MILLIS,
            )
        )
    return tracer_provider, MeterProvider(resource=resource, metric_readers=readers)


def configure_telemetry(service: str, version: str, otlp_endpoint: str | None) -> None:
    """Installs the global providers, unless a process already has SDK providers."""
    if isinstance(trace.get_tracer_provider(), TracerProvider):
        return
    tracer_provider, meter_provider = build_providers(service, version, otlp_endpoint)
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)
    logger.info(
        "telemetry configured",
        extra={"otlp_export": bool(otlp_endpoint)},
    )


def flush_telemetry() -> None:
    """Exports what is buffered, for example before a process exits."""
    tracer_provider = trace.get_tracer_provider()
    if isinstance(tracer_provider, TracerProvider):
        tracer_provider.force_flush()
    meter_provider = metrics.get_meter_provider()
    if isinstance(meter_provider, MeterProvider):
        meter_provider.force_flush()


def instrument_libraries() -> None:
    """Database spans for every psycopg connection: the services' SQLAlchemy engines and
    the agent's checkpoint pool alike. Safe to call more than once.

    Statements are recorded with their placeholders, never with parameter values.
    HTTP clients are instrumented one by one instead (httpx transports), so that only
    calls between our own services carry trace headers, not calls to model providers.
    """
    instrumentor = PsycopgInstrumentor()
    if not instrumentor.is_instrumented_by_opentelemetry:
        instrumentor.instrument()


def current_carrier() -> dict[str, str]:
    """The current trace context as W3C headers (`traceparent`), to store with work
    that continues later or elsewhere: a turn row, an outbox event."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


def context_from(carrier: dict[str, str] | None) -> context.Context | None:
    """The trace context stored by `current_carrier`, or None."""
    return propagate.extract(carrier) if carrier else None
