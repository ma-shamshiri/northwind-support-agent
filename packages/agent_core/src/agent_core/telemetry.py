"""Spans for the agent: one per graph node, model call, tool call and retrieval.

Only the OpenTelemetry API is used here; without a configured provider (a service's
northwind_observability setup) every span is a no-op. Attribute names follow the
OpenTelemetry GenAI semantic conventions where one exists (`gen_ai.*`); cost has no
convention and is `northwind.cost_usd`.

Spans never carry message text, tool arguments or tool results: only names, statuses,
counts and IDs.
"""

import functools
import inspect
from collections.abc import Callable
from typing import Any, cast

from opentelemetry import trace

tracer = trace.get_tracer("agent_core")


def traced_node[F: Callable[..., Any]](name: str, node: F) -> F:
    """`node` inside a span `node <name>`. functools.wraps keeps the signature that
    LangGraph inspects to decide which arguments (runtime, config) to pass."""
    if inspect.iscoroutinefunction(node):

        @functools.wraps(node)
        async def run_async(*args: Any, **kwargs: Any) -> Any:
            with tracer.start_as_current_span(f"node {name}"):
                return await node(*args, **kwargs)

        return cast(F, run_async)

    @functools.wraps(node)
    def run(*args: Any, **kwargs: Any) -> Any:
        with tracer.start_as_current_span(f"node {name}"):
            return node(*args, **kwargs)

    return cast(F, run)
