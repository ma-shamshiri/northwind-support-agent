"""The latency breakdown of one turn, from a trace in Tempo's JSON format."""

from typing import Any

import pytest

from northwind_api.evaluation.latency import breakdown, parse_trace, render

S = 1_000_000_000  # nanoseconds per second
TURN = "7f1c0e2a-0000-4000-8000-000000000001"


def _attribute(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, tuple):
        return {
            "key": key,
            "value": {"arrayValue": {"values": [{"stringValue": v} for v in value]}},
        }
    return {"key": key, "value": {"stringValue": value}}


def _span(
    name: str,
    span_id: str,
    parent: str,
    start: float,
    end: float,
    attributes: dict[str, Any] | None = None,
    events: dict[str, float] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "spanId": span_id,
        "parentSpanId": parent,
        "startTimeUnixNano": str(int(start * S)),
        "endTimeUnixNano": str(int(end * S)),
        "attributes": [_attribute(k, v) for k, v in (attributes or {}).items()],
        "events": [{"name": n, "timeUnixNano": str(int(t * S))} for n, t in (events or {}).items()],
    }


def _usage(
    input_tokens: int, cached: int, output: int, reasoning: int, tools: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "gen_ai.usage.input_tokens": input_tokens,
        "gen_ai.usage.cache_read.input_tokens": cached,
        "gen_ai.usage.output_tokens": output,
        "gen_ai.usage.reasoning.output_tokens": reasoning,
        "northwind.response.tool_calls": tools,
    }


# A knowledge question: search first, then the reply. The request starts at 100 s;
# the first reply text appears 11.5 s after the turn starts (at 111.7 s).
TRACE = {
    "batches": [
        {
            "scopeSpans": [
                {
                    "spans": [
                        _span("POST /v1/threads/{thread_id}/messages", "r", "", 100.0, 113.0),
                        _span(
                            "agent.turn",
                            "t",
                            "r",
                            100.2,
                            112.9,
                            {
                                "northwind.turn.id": TURN,
                                "northwind.turn.time_to_first_text_ms": 11500,
                            },
                        ),
                        _span(
                            "chat gpt-6.1-sol",
                            "c1",
                            "t",
                            100.5,
                            105.5,
                            _usage(3500, 3200, 40, 30, ("search_knowledge",)),
                            {"first_output": 104.5},
                        ),
                        _span("execute_tool search_knowledge", "x", "t", 105.6, 106.4),
                        _span("retrieval", "q", "x", 105.6, 106.4),
                        _span("embeddings", "e", "q", 105.6, 106.1),
                        _span(
                            "chat gpt-6.1-sol",
                            "c2",
                            "t",
                            106.7,
                            112.5,
                            _usage(5000, 3400, 120, 60, ("respond",)),
                            {"first_output": 110.9, "reply_started": 110.9},
                        ),
                    ]
                }
            ]
        }
    ]
}


def test_the_time_before_the_first_text_is_divided_between_its_parts() -> None:
    result = breakdown(TURN, parse_trace(TRACE))

    assert result.first_text == pytest.approx(11.7)
    assert result.before_turn == pytest.approx(0.2)
    assert result.calls_before_text == 2
    # Call 1: 4.0 s to the first chunk, 1.0 s after. Call 2: 4.2 s to the first chunk,
    # then 0.8 s until the first text at 111.7 s (not to the end of the call).
    assert result.model_waiting == pytest.approx(8.2)
    assert result.model_generating == pytest.approx(1.8)
    assert result.tools == pytest.approx(0.8)
    assert result.retrieval == pytest.approx(0.8)
    assert result.embeddings == pytest.approx(0.5)
    assert result.other == pytest.approx(11.7 - 0.2 - 8.2 - 1.8 - 0.8)
    first, second = result.calls
    assert first.to_first_chunk == pytest.approx(4.0)
    assert first.to_reply is None
    assert first.reasoning_tokens == 30
    assert first.tool_calls == ("search_knowledge",)
    assert second.to_reply == pytest.approx(4.2)
    assert second.cached_input_tokens == 3400


def test_the_summary_names_every_component() -> None:
    summary = render([breakdown(TURN, parse_trace(TRACE))])

    assert "| Model: waiting for the first chunk | 8.20 | 8.20 |" in summary
    assert "Model calls started before the first text: mean 2.00, max 2" in summary
    assert "search_knowledge 1" in summary
    assert "of which reasoning mean 45" in summary


def test_a_turn_missing_from_the_trace_is_an_error() -> None:
    with pytest.raises(ValueError, match=r"no agent\.turn span"):
        breakdown("another-turn", parse_trace(TRACE))
