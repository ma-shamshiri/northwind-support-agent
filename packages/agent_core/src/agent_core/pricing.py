"""Model prices, for the cost of every model call at runtime and in evaluations.

USD per 1M tokens, standard tier. OpenAI prices from developers.openai.com/api/docs/pricing,
read on 2026-11-09 (results/agent-smoke/criteria.md). Google prices from
aistudio.google.com/docs/pricing (ai.google.dev/gemini-api/docs/pricing redirects there),
read on 2026-11-12: the paid tier's introductory rates until 2026-12-31, thinking tokens
billed as output; they double on 2027-01-01. Evaluation runs record these prices with
their results, so a later price change does not rewrite what a run cost.

A model without a recorded price (the scripted model in tests and demo mode) costs 0.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPrice:
    input: float
    cached_input: float
    output: float


PRICES: dict[str, ModelPrice] = {
    "gpt-6-luna": ModelPrice(input=0.10, cached_input=0.01, output=0.50),
    "gpt-6.1-sol": ModelPrice(input=2.00, cached_input=0.10, output=10.00),
    "gemini-3.6-flash": ModelPrice(input=0.75, cached_input=0.075, output=3.75),
    "gemini-3.5-flash-lite": ModelPrice(input=0.30, cached_input=0.03, output=2.50),
}
# text-embedding-3-large, used for the agent's query embeddings.
EMBEDDING_PRICE = 0.13
# The name the scripted model reports as the model that answered.
SCRIPTED_MODEL = "scripted"
# Which provider serves each model, for telemetry (gen_ai.provider.name).
PROVIDERS: dict[str, str] = {
    "gpt-6-luna": "openai",
    "gpt-6.1-sol": "openai",
    "gemini-3.6-flash": "google",
    "gemini-3.5-flash-lite": "google",
    # agent_core.testing.ScriptedChatModel: tests and the API's scripted demo mode.
    SCRIPTED_MODEL: "scripted",
}
PRICE_SOURCE = (
    "developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier;"
    " aistudio.google.com/docs/pricing, read 2026-11-12, paid tier introductory rates"
)


def call_cost(model: str, input_tokens: int, cached_input_tokens: int, output_tokens: int) -> float:
    """Expected cost of one model call in USD: cached input at the cached price."""
    price = PRICES.get(model)
    if price is None:
        return 0.0
    uncached = input_tokens - cached_input_tokens
    total = (
        uncached * price.input
        + cached_input_tokens * price.cached_input
        + output_tokens * price.output
    )
    return total / 1e6


def provider_of(model: str) -> str:
    return PROVIDERS.get(model, "unknown")


def billable(model: str) -> bool:
    """Whether calls answered by `model` count toward token budgets and spending. Only
    the scripted model does not: it costs nothing, and demo traffic must not use up a
    customer's budget or the day's spending. Judged by the model that answered (the
    provider's report), since demo mode runs the scripted model under the configured
    model's name. A real model without a recorded price still counts its tokens."""
    return provider_of(model) != "scripted"


def embedding_cost(tokens: int) -> float:
    return tokens * EMBEDDING_PRICE / 1e6
