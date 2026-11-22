"""The voice worker's logs: one redacted line per record, even after LiveKit's CLI has
set up its own logging (it adds an unredacted handler of its own on stdout)."""

import io
import json
import logging
from collections.abc import Iterator

import pytest
from livekit.agents.cli import cli as livekit_cli

from northwind_observability.logs import JsonFormatter
from northwind_voice.main import keep_only_our_log_handlers

# LiveKit imports `setup_logging` into its CLI module without exporting it.
CLI = vars(livekit_cli)

# Long enough and mixed enough to look like an API key to the redaction patterns.
SECRET = "sk" + "a1b2c3d4" * 5


@pytest.fixture
def ours() -> Iterator[io.StringIO]:
    """Our JSON handler on the root logger, as `configure_logging` installs it; the
    root logger and LiveKit's CLI are restored afterwards."""
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    saved_setup = CLI["setup_logging"]
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter("northwind-voice"))
    root.addHandler(handler)
    root.setLevel(logging.WARNING)
    try:
        yield stream
    finally:
        CLI["setup_logging"] = saved_setup
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


def _lines(stream: io.StringIO) -> list[str]:
    return [line for line in stream.getvalue().splitlines() if line]


def test_livekit_setup_alone_adds_a_second_root_handler(ours: io.StringIO) -> None:
    # Why the wrapper exists: without it, LiveKit's handler joins ours.
    before = len(logging.getLogger().handlers)
    CLI["setup_logging"]("INFO", devmode=False, console=False)
    assert len(logging.getLogger().handlers) == before + 1


def test_one_redacted_line_per_record_after_livekit_setup(
    ours: io.StringIO, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    before = list(root.handlers)
    keep_only_our_log_handlers()
    CLI["setup_logging"]("DEBUG", devmode=False, console=False)

    assert root.handlers == before
    assert root.level == logging.WARNING  # ours, not LiveKit's DEBUG

    logging.getLogger("livekit.agents").warning("registered worker with key %s", SECRET)

    lines = _lines(ours)
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["message"] == "registered worker with key [redacted]"
    assert SECRET not in capsys.readouterr().out
