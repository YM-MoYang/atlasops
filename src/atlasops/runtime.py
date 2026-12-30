"""Process-wide cached runtime providers for embeddings, rerankers, and Qdrant."""

from __future__ import annotations

import atexit
import os
from functools import lru_cache
from pathlib import Path
from threading import RLock

from qdrant_client import QdrantClient

from atlasops.embedding import (
    EmbeddingProvider,
    embedding_provider_from_environment,
)
from atlasops.reranking import (
    RerankerProvider,
    reranker_from_environment,
)

_QDRANT_LOCK = RLock()
_QDRANT_CLIENTS: dict[tuple[str, str], QdrantClient] = {}


def _embedding_cache_key() -> tuple[str, str, str, str, str, str]:
    return (
        os.getenv("ATLASOPS_EMBEDDING_MODE", "feature_hash").strip().lower(),
        os.getenv("ATLASOPS_EMBEDDING_MODEL", "BAAI/bge-m3"),
        os.getenv("ATLASOPS_EMBEDDING_DEVICE", ""),
        os.getenv("ATLASOPS_EMBEDDING_BATCH_SIZE", "32"),
        os.getenv("ATLASOPS_EMBEDDING_QUERY_PREFIX", ""),
        os.getenv("ATLASOPS_EMBEDDING_DIMENSION", "256"),
    )


def _reranker_cache_key() -> tuple[str, str, str, str, str]:
    return (
        os.getenv("ATLASOPS_RERANKER_MODE", "lexical").strip().lower(),
        os.getenv("ATLASOPS_RERANKER_MODEL", "BAAI/bge-reranker-base"),
        os.getenv("ATLASOPS_RERANKER_DEVICE", ""),
        os.getenv("ATLASOPS_RERANKER_BATCH_SIZE", "16"),
        os.getenv("ATLASOPS_RERANKER_MAX_LENGTH", "512"),
    )


@lru_cache(maxsize=4)
def _cached_embedding(_key: tuple[str, str, str, str, str, str]) -> EmbeddingProvider:
    return embedding_provider_from_environment()


@lru_cache(maxsize=4)
def _cached_reranker(_key: tuple[str, str, str, str, str]) -> RerankerProvider:
    return reranker_from_environment()


def get_cached_embedding_provider() -> EmbeddingProvider:
    return _cached_embedding(_embedding_cache_key())


def get_cached_reranker_provider() -> RerankerProvider:
    return _cached_reranker(_reranker_cache_key())


def get_shared_qdrant_client() -> QdrantClient:
    """Return a shared QdrantClient so local file storage never hits lock conflicts."""

    url = (os.getenv("ATLASOPS_QDRANT_URL") or "").strip()
    if url:
        key = ("url", url)
    else:
        path = Path(os.getenv("ATLASOPS_QDRANT_PATH", "local/qdrant")).resolve()
        path.mkdir(parents=True, exist_ok=True)
        key = ("path", str(path))

    with _QDRANT_LOCK:
        client = _QDRANT_CLIENTS.get(key)
        if client is None:
            client = QdrantClient(url=key[1]) if key[0] == "url" else QdrantClient(path=key[1])
            _QDRANT_CLIENTS[key] = client
        return client


def close_shared_qdrant_clients() -> None:
    with _QDRANT_LOCK:
        clients = list(_QDRANT_CLIENTS.values())
        _QDRANT_CLIENTS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            continue


def clear_runtime_caches() -> None:
    _cached_embedding.cache_clear()
    _cached_reranker.cache_clear()
    close_shared_qdrant_clients()


atexit.register(close_shared_qdrant_clients)
