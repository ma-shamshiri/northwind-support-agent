"""Embedding providers: OpenAI for real runs, a deterministic fake for tests.

An embedding is a list of numbers that represents the meaning of a text; texts with
similar meaning get vectors pointing in similar directions, which is what vector
search compares.

The OpenAI provider is only built when a command explicitly asks for it. Tests and CI
use `FakeEmbeddings`, which needs no network and costs nothing.
"""

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from openai import AsyncOpenAI

# Default output sizes, from OpenAI's embeddings guide (checked 2026-11-09). Both
# models accept a smaller `dimensions` value.
OPENAI_DEFAULT_DIMENSIONS = {"text-embedding-3-small": 1536, "text-embedding-3-large": 3072}
DEFAULT_OPENAI_MODEL = "text-embedding-3-small"
# The retrieval default, chosen from evaluation results (docs/adr/0003-retrieval-design.md):
# the large model shortened to 1536 dimensions.
DEFAULT_RETRIEVAL_MODEL = "text-embedding-3-large"
DEFAULT_RETRIEVAL_DIMENSIONS = 1536
FAKE_MODEL = "fake-hash"
FAKE_DIMENSIONS = 64

_WORD = re.compile(r"\w+")


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    # As reported by the provider for this request.
    tokens: int


class EmbeddingProvider(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        """One vector per text, in the same order. One provider request per call."""
        ...


class FakeEmbeddings:
    """Deterministic, offline embeddings for tests.

    Each word is hashed to one of `dimensions` positions with a sign, and the sum is
    normalised to length 1. Texts sharing words get similar vectors, so retrieval
    tests behave sensibly; there is no understanding of meaning beyond that.
    `calls` and `inputs` count usage, so tests can assert that nothing was embedded.
    """

    def __init__(self, dimensions: int = FAKE_DIMENSIONS, model: str = FAKE_MODEL) -> None:
        self._dimensions = dimensions
        self._model = model
        self.calls = 0
        self.inputs = 0

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        self.calls += 1
        self.inputs += len(texts)
        vectors = [self._vector(text) for text in texts]
        tokens = sum(len(_WORD.findall(text)) for text in texts)
        return EmbeddingResult(vectors, tokens)

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self._dimensions
        for word in _WORD.findall(text.lower()):
            digest = hashlib.sha256(word.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self._dimensions
            vector[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0:
            # Cosine distance is undefined for a zero vector.
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]


class OpenAIEmbeddings:
    """OpenAI embeddings through the official SDK.

    The SDK retries connection errors, 408, 409, 429 and 5xx responses with
    exponential backoff (`max_retries`, default 2 here) and applies `timeout` to each
    request. Broader reliability work (circuit breaking, budgets) is milestone 10.
    """

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_OPENAI_MODEL,
        dimensions: int | None = None,
        *,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        if model not in OPENAI_DEFAULT_DIMENSIONS:
            raise ValueError(f"unsupported model {model!r}")
        self._model = model
        self._dimensions = dimensions or OPENAI_DEFAULT_DIMENSIONS[model]
        self._client = AsyncOpenAI(
            api_key=api_key, timeout=timeout_seconds, max_retries=max_retries
        )

    @property
    def model(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        response = await self._client.embeddings.create(
            model=self._model, input=list(texts), dimensions=self._dimensions
        )
        ordered = sorted(response.data, key=lambda item: item.index)
        vectors = [list(item.embedding) for item in ordered]
        if len(vectors) != len(texts) or any(len(v) != self._dimensions for v in vectors):
            raise RuntimeError("embedding response does not match the request")
        return EmbeddingResult(vectors, response.usage.total_tokens)

    async def close(self) -> None:
        await self._client.close()
