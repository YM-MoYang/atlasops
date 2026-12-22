"""Embedding-provider contract and deterministic local fallback."""

from __future__ import annotations

import math
import os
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


class EmbeddingProviderError(RuntimeError):
    """Raised when a configured embedding model cannot be loaded or used."""


class SentenceTransformerEmbeddingProvider:
    def __init__(
        self,
        model_name: str,
        *,
        device: str | None = None,
        batch_size: int = 32,
        normalize_embeddings: bool = True,
        query_prefix: str = "",
        model: object | None = None,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.model_name = model_name
        self.device = device
        self.batch_size = batch_size
        self.normalize_embeddings = normalize_embeddings
        self.query_prefix = query_prefix
        if model is not None:
            self.model = model
        else:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as error:
                raise EmbeddingProviderError(
                    "sentence-transformers is required for this embedding "
                    "provider; install the optional ml dependencies"
                ) from error
            try:
                self.model = SentenceTransformer(
                    model_name,
                    device=device,
                )
            except Exception as error:
                raise EmbeddingProviderError(
                    f"unable to load embedding model {model_name}: {error}"
                ) from error

    @property
    def dimension(self) -> int:
        try:
            dimension_getter = getattr(
                self.model,
                "get_embedding_dimension",
                None,
            )
            if dimension_getter is None:
                dimension_getter = self.model.get_sentence_embedding_dimension
            dimension = dimension_getter()
        except Exception as error:
            raise EmbeddingProviderError(
                "embedding model did not expose a vector dimension"
            ) from error
        if not isinstance(dimension, int) or dimension <= 0:
            raise EmbeddingProviderError("embedding model returned invalid dimension")
        return dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return self._encode(list(texts))

    def embed_query(self, text: str) -> list[float]:
        return self._encode([f"{self.query_prefix}{text}"])[0]

    def _encode(self, texts: list[str]) -> list[list[float]]:
        try:
            encoded = self.model.encode(
                texts,
                batch_size=self.batch_size,
                normalize_embeddings=self.normalize_embeddings,
                show_progress_bar=False,
            )
            vectors = (
                encoded.tolist()
                if hasattr(encoded, "tolist")
                else [list(vector) for vector in encoded]
            )
        except Exception as error:
            raise EmbeddingProviderError(
                f"embedding inference failed: {error}"
            ) from error
        vectors = [[float(value) for value in vector] for vector in vectors]
        if len(vectors) != len(texts):
            raise EmbeddingProviderError("embedding model returned wrong vector count")
        if any(
            not vector
            or any(not math.isfinite(value) for value in vector)
            for vector in vectors
        ):
            raise EmbeddingProviderError("embedding model returned invalid vectors")
        return vectors


def embedding_provider_from_environment() -> EmbeddingProvider:
    mode = os.getenv("ATLASOPS_EMBEDDING_MODE", "feature_hash").strip().lower()
    if mode == "feature_hash":
        return FeatureHashEmbedder(
            dimension=int(os.getenv("ATLASOPS_EMBEDDING_DIMENSION", "256"))
        )
    if mode == "sentence_transformers":
        return SentenceTransformerEmbeddingProvider(
            model_name=os.getenv("ATLASOPS_EMBEDDING_MODEL", "BAAI/bge-m3"),
            device=os.getenv("ATLASOPS_EMBEDDING_DEVICE") or None,
            batch_size=int(os.getenv("ATLASOPS_EMBEDDING_BATCH_SIZE", "32")),
            query_prefix=os.getenv("ATLASOPS_EMBEDDING_QUERY_PREFIX", ""),
        )
    raise EmbeddingProviderError(f"unsupported embedding mode: {mode}")

