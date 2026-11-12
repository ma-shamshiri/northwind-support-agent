"""JSON log format, trace IDs and redaction."""

import json
import logging
import sys

import pytest
from opentelemetry.sdk.trace import TracerProvider

from northwind_observability.logs import REDACTED, JsonFormatter, redact


def _record(message: str, *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("northwind.test", logging.INFO, __file__, 1, message, args, None)
    record.__dict__.update(extra)
    return record


@pytest.mark.parametrize(
    "text",
    [
        "customer jane.doe+billing@example.co.uk wrote",
        "call me on +1 415 555 0132 tomorrow",
        "call me on 415-555-0132",
        "Authorization: Bearer abc.def-ghi_jkl",
        "token Xq3v_9kLmN2pR8sT4uVwY6zA1bC5dE7fG0hJ-K2mN4o",
        "postgresql+psycopg://northwind:hunter2pass@127.0.0.1:5432/northwind",
        "key sk-proj-aB3dE5fG7hJ9kL1mN3pQ5rS7",
    ],
)
def test_redact_masks_personal_data_and_secrets(text: str) -> None:
    redacted = redact(text)

    assert REDACTED in redacted
    for secret in (
        "jane.doe",
        "555",
        "abc.def",
        "Xq3v_9kLm",
        "hunter2pass",
        "aB3dE5fG7",
    ):
        assert secret not in redacted


@pytest.mark.parametrize(
    "text",
    [
        "turn 0b9e1c34-5f2a-4d8e-9a7b-3c1d2e4f5a6b finished",
        "invoice for 2026-11-12 is due 2026-12-01T10:00:00Z",
        "credit of 2500 cents, attempt 2 of 3, 4321 ms",
        "route POST /v1/threads/{thread_id}/messages",
    ],
)
def test_redact_keeps_ids_dates_and_numbers(text: str) -> None:
    assert redact(text) == text


def test_json_line_has_fields_extras_and_redaction() -> None:
    line = JsonFormatter("northwind-api").format(
        _record("sent to %s", "jane@example.com", turn_id="t-1", attempt=2)
    )

    entry = json.loads(line)
    assert entry["level"] == "INFO"
    assert entry["logger"] == "northwind.test"
    assert entry["service"] == "northwind-api"
    assert entry["message"] == f"sent to {REDACTED}"
    assert entry["turn_id"] == "t-1"
    assert entry["attempt"] == 2
    assert "trace_id" not in entry


def test_json_line_carries_the_current_trace() -> None:
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("turn") as span:
        entry = json.loads(JsonFormatter("northwind-api").format(_record("inside")))

    context = span.get_span_context()
    assert entry["trace_id"] == format(context.trace_id, "032x")
    assert entry["span_id"] == format(context.span_id, "016x")


def test_exception_text_is_redacted() -> None:
    try:
        raise RuntimeError("could not reach jane@example.com")
    except RuntimeError:
        record = _record("failed")
        record.exc_info = sys.exc_info()

    entry = json.loads(JsonFormatter("northwind-api").format(record))
    assert "RuntimeError" in entry["exception"]
    assert "jane@example.com" not in entry["exception"]
