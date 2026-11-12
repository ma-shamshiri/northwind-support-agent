"""Structured JSON logs with trace IDs, and redaction of personal data and secrets.

Every log line is one JSON object: time, level, logger, message, service, and the
current trace and span IDs when a span is active, so a line found by searching for a
trace ID belongs to that customer turn. Fields passed with `extra=` are included.

What reaches the logs is first the caller's responsibility: message text, tool
arguments and tokens are never passed to a logger. `redact` is the safety net behind
that rule. It masks email addresses, phone numbers, bearer tokens, credentials in URLs
and long token-like strings in every string field, including exception text.
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal

from opentelemetry import trace

LogFormat = Literal["json", "text"]

REDACTED = "[redacted]"

# Order matters: credentials in URLs before email addresses, because "user:pass@host"
# would otherwise be half-matched as an email address.
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"://[^/\s:@]+:[^/\s@]+@"), f"://{REDACTED}@"),
    (re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+"), f"Bearer {REDACTED}"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), REDACTED),
    # 10 to 15 digits, optionally led by "+" and separated by spaces, dots or hyphens.
    # The boundaries exclude hyphens and word characters, so dates ("2026-11-12", 8
    # digits) and UUIDs (hex groups joined by hyphens) are never matched.
    (re.compile(r"(?<![\w-])\+?\d(?:[ .-]?\d){9,14}(?![\w-])"), REDACTED),
    # Generated tokens (secrets.token_urlsafe, API keys): 32 or more URL-safe
    # characters with at least one letter and one digit. UUIDs are excluded so that
    # record IDs stay readable.
    (
        re.compile(
            r"(?<![\w-])"
            r"(?![0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![\w-]))"
            r"(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{32,}(?![\w-])",
        ),
        REDACTED,
    ),
)

# Attributes every LogRecord has; anything else on a record came from `extra=`.
_STANDARD_ATTRIBUTES = frozenset(
    logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys() | {"message", "asctime"}
)


def redact(text: str) -> str:
    """Masks personal data and secrets in `text`."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, bool | int | float) or value is None:
        return value
    return redact(str(value))


class JsonFormatter(logging.Formatter):
    """Formats each record as one JSON object, redacted."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
            "service": self._service,
        }
        # Formatting runs synchronously inside the logging call, so the current span
        # is the one that was active where the line was logged.
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            entry["trace_id"] = format(context.trace_id, "032x")
            entry["span_id"] = format(context.span_id, "016x")
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRIBUTES and not key.startswith("_"):
                entry[key] = _redact_value(value)
        if record.exc_info:
            entry["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(entry, ensure_ascii=False)


class RedactingTextFormatter(logging.Formatter):
    """The plain text format, for reading logs in a terminal, redacted like JSON."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(service: str, level: str, log_format: LogFormat = "json") -> None:
    """Sends every log line to stderr in `log_format`, redacted.

    Does nothing if the root logger already has handlers, as `logging.basicConfig`
    does: a test runner or an embedding process keeps its own setup.
    """
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(
        JsonFormatter(service) if log_format == "json" else RedactingTextFormatter()
    )
    root.addHandler(handler)
    root.setLevel(level)
    # Uvicorn configures its own loggers with their own text handlers before the app
    # is created. Routing them through the root handler gives access and server logs
    # the same format and redaction.
    for name in ("uvicorn", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
