"""Embedding-provider contract and deterministic local fallback."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from hashlib import blake2b
from typing import Protocol

TOKEN_PATTERN = re.compile(r"[a-z0-9]+")
CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


class EmbeddingProvider(Protocol):
    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FeatureHashEmbedder:
    """Deterministic dense vectors for tests and offline development.

    This adapter is intentionally lexical. Production deployments should replace it
    with a semantic model such as a BGE or Qwen embedding provider.
    """

    def __init__(self, dimension: int = 256) -> None:
        if dimension < 16:
            raise ValueError("embedding dimension must be at least 16")
        self._dimension = dimension

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    def _embed(self, text: str) -> list[float]:
        normalized = text.lower()
        words = TOKEN_PATTERN.findall(normalized)
        cjk = CJK_PATTERN.findall(normalized)
        features = words + cjk
        features.extend(
            f"{left} {right}"
            for left, right in zip(words, words[1:], strict=False)
        )
        features.extend("".join(cjk[index : index + 2]) for index in range(len(cjk) - 1))
        if not features:
            features = ["<empty>"]

        vector = [0.0] * self._dimension
        for feature in features:
            digest = blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            bucket = value % self._dimension
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[bucket] += sign

        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0:
            vector[0] = 1.0
            return vector
        return [value / norm for value in vector]

