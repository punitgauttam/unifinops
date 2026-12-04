"""Embedder interface. Default: deterministic local hashing embedder (no model download, no key).
LiteLLM embeddings are used only when EMBEDDING_MODEL is set."""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer

EMBEDDING_DIM = 512


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Hashing trick over word unigrams and bigrams into a fixed EMBEDDING_DIM space, L2-normed."""

    def __init__(self, dim: int = EMBEDDING_DIM) -> None:
        self._dim = dim
        self._vectorizer = HashingVectorizer(
            n_features=dim,
            alternate_sign=False,
            ngram_range=(1, 2),
            norm="l2",
            stop_words="english",
            lowercase=True,
        )

    @property
    def name(self) -> str:
        return f"hashing-v1-{self._dim}"

    @property
    def dim(self) -> int:
        return self._dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        matrix = self._vectorizer.transform(list(texts)).toarray().astype(np.float32)
        return [[float(x) for x in row] for row in matrix]


class LiteLLMEmbedder:
    def __init__(self, model: str, dim: int = EMBEDDING_DIM, embedding: Any = None) -> None:
        self._model, self._dim = model, dim
        if embedding is None:
            import litellm

            embedding = litellm.embedding
        self._embedding = embedding

    @property
    def name(self) -> str:
        return f"litellm:{self._model}:{self._dim}"

    @property
    def dim(self) -> int:
        return self._dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        response = self._embedding(model=self._model, input=list(texts), dimensions=self._dim)
        return [list(map(float, item["embedding"])) for item in response["data"]]


def get_embedder() -> Embedder:
    model = os.environ.get("EMBEDDING_MODEL")
    return LiteLLMEmbedder(model) if model else HashingEmbedder()
