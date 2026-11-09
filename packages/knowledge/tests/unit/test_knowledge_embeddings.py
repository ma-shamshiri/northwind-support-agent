import math
from types import SimpleNamespace
from typing import Any

import pytest

from northwind_knowledge.config import KnowledgeSettings
from northwind_knowledge.embeddings import FakeEmbeddings, OpenAIEmbeddings


async def test_fake_embeddings_are_deterministic_unit_vectors() -> None:
    provider = FakeEmbeddings(dimensions=16)
    first = await provider.embed(["gateway reset", "billing date"])
    second = await provider.embed(["gateway reset", "billing date"])
    assert first.vectors == second.vectors
    assert all(len(v) == 16 for v in first.vectors)
    assert all(math.isclose(math.hypot(*v), 1.0) for v in first.vectors)
    assert first.tokens == 4
    assert (provider.calls, provider.inputs) == (2, 4)


async def test_fake_embeddings_reflect_shared_words() -> None:
    provider = FakeEmbeddings()
    a, b, c = (await provider.embed(["reset the gateway", "gateway reset", "invoice due"])).vectors

    def cosine(x: list[float], y: list[float]) -> float:
        return sum(p * q for p, q in zip(x, y, strict=True))

    assert cosine(a, b) > cosine(a, c)


async def test_fake_embeddings_never_return_a_zero_vector() -> None:
    (vector,) = (await FakeEmbeddings().embed(["..."])).vectors
    assert math.isclose(math.hypot(*vector), 1.0)


def test_openai_provider_defaults_and_rejects_unknown_models() -> None:
    assert OpenAIEmbeddings("test-key").dimensions == 1536
    assert OpenAIEmbeddings("test-key", "text-embedding-3-large").dimensions == 3072
    assert OpenAIEmbeddings("test-key", dimensions=512).dimensions == 512
    with pytest.raises(ValueError, match="unsupported model"):
        OpenAIEmbeddings("test-key", "text-embedding-ada-002")


class _StubEmbeddings:
    """Stands in for the SDK's embeddings resource; no network."""

    def __init__(self, data: list[Any], tokens: int) -> None:
        self.response = SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=tokens))
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        return self.response


def _provider_with(stub: _StubEmbeddings) -> OpenAIEmbeddings:
    provider = OpenAIEmbeddings("test-key", dimensions=2)
    provider._client = SimpleNamespace(embeddings=stub)  # type: ignore[assignment]
    return provider


async def test_openai_provider_orders_by_index_and_reports_tokens() -> None:
    stub = _StubEmbeddings(
        [
            SimpleNamespace(index=1, embedding=[0.0, 1.0]),
            SimpleNamespace(index=0, embedding=[1.0, 0.0]),
        ],
        tokens=7,
    )
    result = await _provider_with(stub).embed(["first", "second"])
    assert result.vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert result.tokens == 7
    assert stub.requests == [
        {"model": "text-embedding-3-small", "input": ["first", "second"], "dimensions": 2}
    ]


async def test_openai_provider_rejects_a_mismatched_response() -> None:
    stub = _StubEmbeddings([SimpleNamespace(index=0, embedding=[1.0, 0.0, 0.0])], tokens=1)
    with pytest.raises(RuntimeError, match="does not match"):
        await _provider_with(stub).embed(["only one"])


def test_blank_api_key_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user@localhost/db")
    monkeypatch.setenv("OPENAI_API_KEY", "  ")
    assert KnowledgeSettings().openai_api_key is None
