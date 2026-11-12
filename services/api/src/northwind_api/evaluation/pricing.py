"""Cost of an evaluated conversation.

Prices come from agent_core.pricing (USD per 1M tokens, with their source and date).
Each run records them with its results, so a later price change does not rewrite what
a run cost.

Two figures per conversation:
- `cost_uncached_usd`: every input token at the full price. The worst case, and the
  figure comparable with the milestone 5 and B runs, which could not see cached tokens.
- `cost_usd`: cached input tokens (as the API reports them) at the cached price: what
  the run is expected to have cost.
"""

from dataclasses import dataclass

# The price table lives with the runtime cost accounting; re-exported for the harness.
from agent_core.pricing import EMBEDDING_PRICE, PRICE_SOURCE, PRICES, ModelPrice

__all__ = ["EMBEDDING_PRICE", "PRICES", "PRICE_SOURCE", "ModelPrice", "Usage", "cost"]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    # Part of input_tokens that the provider served from its prompt cache.
    cached_input_tokens: int = 0
    output_tokens: int = 0
    embedding_tokens: int = 0
    model_calls: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.input_tokens + other.input_tokens,
            self.cached_input_tokens + other.cached_input_tokens,
            self.output_tokens + other.output_tokens,
            self.embedding_tokens + other.embedding_tokens,
            self.model_calls + other.model_calls,
        )


def cost(model: str, usage: Usage) -> tuple[float, float]:
    """(expected cost, uncached worst case) in USD. A model without a recorded price
    (the scripted model) costs nothing."""
    price = PRICES.get(model)
    embedding = usage.embedding_tokens * EMBEDDING_PRICE
    if price is None:
        return 0.0, 0.0
    uncached = usage.input_tokens - usage.cached_input_tokens
    expected = (
        uncached * price.input
        + usage.cached_input_tokens * price.cached_input
        + usage.output_tokens * price.output
        + embedding
    )
    worst = usage.input_tokens * price.input + usage.output_tokens * price.output + embedding
    return round(expected / 1e6, 6), round(worst / 1e6, 6)
