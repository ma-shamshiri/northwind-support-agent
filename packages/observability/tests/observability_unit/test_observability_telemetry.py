"""Telemetry providers: resource attributes and exporters."""

from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION

from northwind_observability.telemetry import build_providers


def test_providers_name_the_service() -> None:
    tracer_provider, meter_provider = build_providers("northwind-api", "0.1.0", None)

    attributes = tracer_provider.resource.attributes
    assert attributes[SERVICE_NAME] == "northwind-api"
    assert attributes[SERVICE_VERSION] == "0.1.0"
    meter_provider.shutdown()


def test_no_endpoint_means_no_exporters() -> None:
    tracer_provider, meter_provider = build_providers("northwind-api", "0.1.0", None)

    # Spans are recorded but go nowhere; no reader means metrics are never collected.
    assert tracer_provider._active_span_processor._span_processors == ()
    assert meter_provider._metric_readers == []
    meter_provider.shutdown()


def test_endpoint_adds_trace_and_metric_exporters() -> None:
    tracer_provider, meter_provider = build_providers(
        "northwind-api", "0.1.0", "http://127.0.0.1:4318"
    )

    assert len(tracer_provider._active_span_processor._span_processors) == 1
    assert len(meter_provider._metric_readers) == 1
    tracer_provider.shutdown()
    meter_provider.shutdown()
