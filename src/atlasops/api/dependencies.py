"""Shared API dependencies."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, Depends
from qdrant_client import QdrantClient
from sqlalchemy.orm import Session

from atlasops.conversation import ConversationalRetrievalService
from atlasops.db.session import get_database_url, get_session
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import EmbeddingProvider
from atlasops.generation import (
    GenerationProvider,
    generation_provider_from_environment,
)
from atlasops.hybrid import HybridRetrievalConfig, HybridRetrievalService
from atlasops.ingestion import JobDispatcher, run_ingestion_job
from atlasops.model_profiles import profile_for_embedding_mode
from atlasops.multihop import (
    MultiHopRetrievalConfig,
    MultiHopRetrievalService,
)
from atlasops.qa import GroundedQAService
from atlasops.reranking import (
    RerankerProvider,
    RerankRetrievalConfig,
    RerankRetrievalService,
)
from atlasops.retrieval import DenseRetrievalService
from atlasops.runtime import (
    get_cached_embedding_provider,
    get_cached_reranker_provider,
    get_shared_qdrant_client,
)
from atlasops.sparse import SparseRetrievalService
from atlasops.sparse_cache import get_cached_sparse_service
from atlasops.storage import LocalObjectStore
from atlasops.worker import DatabaseJobDispatcher


class BackgroundJobDispatcher:
    def __init__(
        self,
        background_tasks: BackgroundTasks,
        *,
        database_url: str | None = None,
        storage_root: str | None = None,
    ) -> None:
        self.background_tasks = background_tasks
        self.database_url = database_url
        self.storage_root = storage_root

    def enqueue(self, job_id: str) -> None:
        self.background_tasks.add_task(
            run_ingestion_job,
            job_id,
            database_url=self.database_url or get_database_url(),
            storage_root=self.storage_root
            or str(Path(os.getenv("ATLASOPS_STORAGE_DIR", "local/storage")).resolve()),
        )


def get_object_store() -> LocalObjectStore:
    root = Path(os.getenv("ATLASOPS_STORAGE_DIR", "local/storage")).resolve()
    return LocalObjectStore(root)


def get_job_dispatcher(background_tasks: BackgroundTasks) -> JobDispatcher:
    mode = os.getenv("ATLASOPS_DISPATCHER_MODE", "background").strip().lower()
    if mode == "database":
        return DatabaseJobDispatcher()
    return BackgroundJobDispatcher(
        background_tasks,
        database_url=get_database_url(),
        storage_root=str(
            Path(os.getenv("ATLASOPS_STORAGE_DIR", "local/storage")).resolve()
        ),
    )


def get_embedding_provider() -> EmbeddingProvider:
    return get_cached_embedding_provider()


def get_qdrant_client() -> Generator[QdrantClient]:
    yield get_shared_qdrant_client()


def get_retrieval_service(
    session: Annotated[Session, Depends(get_session)],
    client: Annotated[QdrantClient, Depends(get_qdrant_client)],
    embedder: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> DenseRetrievalService:
    profile = profile_for_embedding_mode(
        os.getenv("ATLASOPS_EMBEDDING_MODE", "feature_hash")
    )
    index = QdrantDenseIndex(
        client,
        collection_name=os.getenv(
            "ATLASOPS_QDRANT_COLLECTION",
            "atlasops_dense",
        ),
        vector_size=embedder.dimension,
    )
    return DenseRetrievalService(
        session,
        index,
        embedder,
        min_score=float(
            os.getenv(
                "ATLASOPS_MIN_RETRIEVAL_SCORE",
                str(profile.dense_min_score),
            )
        ),
    )


def get_dense_index_service(
    session: Annotated[Session, Depends(get_session)],
    client: Annotated[QdrantClient, Depends(get_qdrant_client)],
    embedder: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
) -> DenseIndexService:
    index = QdrantDenseIndex(
        client,
        collection_name=os.getenv(
            "ATLASOPS_QDRANT_COLLECTION",
            "atlasops_dense",
        ),
        vector_size=embedder.dimension,
    )
    return DenseIndexService(session, index, embedder)


def get_generation_provider() -> GenerationProvider:
    return generation_provider_from_environment()


def get_sparse_retrieval_service(
    session: Annotated[Session, Depends(get_session)],
) -> SparseRetrievalService:
    profile = profile_for_embedding_mode(
        os.getenv("ATLASOPS_EMBEDDING_MODE", "feature_hash")
    )
    return get_cached_sparse_service(
        session,
        minimum_score=float(
            os.getenv(
                "ATLASOPS_SPARSE_MIN_SCORE",
                str(profile.sparse_min_score),
            )
        ),
    )


def get_hybrid_retrieval_service(
    session: Annotated[Session, Depends(get_session)],
    dense: Annotated[DenseRetrievalService, Depends(get_retrieval_service)],
    sparse: Annotated[
        SparseRetrievalService,
        Depends(get_sparse_retrieval_service),
    ],
) -> HybridRetrievalService:
    profile = profile_for_embedding_mode(
        os.getenv("ATLASOPS_EMBEDDING_MODE", "feature_hash")
    )
    config = HybridRetrievalConfig(
        rrf_k=int(
            os.getenv("ATLASOPS_HYBRID_RRF_K", str(profile.rrf_k))
        ),
        dense_weight=float(
            os.getenv(
                "ATLASOPS_HYBRID_DENSE_WEIGHT",
                str(profile.dense_weight),
            )
        ),
        sparse_weight=float(
            os.getenv(
                "ATLASOPS_HYBRID_SPARSE_WEIGHT",
                str(profile.sparse_weight),
            )
        ),
        dense_candidate_limit=int(
            os.getenv("ATLASOPS_HYBRID_DENSE_LIMIT", "20")
        ),
        sparse_candidate_limit=int(
            os.getenv("ATLASOPS_HYBRID_SPARSE_LIMIT", "20")
        ),
    )
    return HybridRetrievalService(
        session,
        dense,
        sparse,
        config=config,
    )


def get_reranker_provider() -> RerankerProvider:
    return get_cached_reranker_provider()


def get_hybrid_rerank_service(
    hybrid: Annotated[
        HybridRetrievalService,
        Depends(get_hybrid_retrieval_service),
    ],
    reranker: Annotated[RerankerProvider, Depends(get_reranker_provider)],
) -> RerankRetrievalService:
    return RerankRetrievalService(
        hybrid,
        reranker,
        config=RerankRetrievalConfig(
            candidate_limit=int(
                os.getenv("ATLASOPS_RERANK_CANDIDATE_LIMIT", "20")
            ),
            minimum_score=float(
                os.getenv(
                    "ATLASOPS_RERANK_MIN_SCORE",
                    "0.0"
                    if os.getenv("ATLASOPS_RERANKER_MODE", "lexical")
                    == "sentence_transformers"
                    else "0.05",
                )
            ),
            max_per_logical_document=int(
                os.getenv("ATLASOPS_RERANK_MAX_PER_DOCUMENT", "2")
            ),
        ),
    )


def get_multihop_retrieval_service(
    session: Annotated[Session, Depends(get_session)],
    reranked: Annotated[
        RerankRetrievalService,
        Depends(get_hybrid_rerank_service),
    ],
) -> MultiHopRetrievalService:
    return MultiHopRetrievalService(
        reranked,
        session=session,
        config=MultiHopRetrievalConfig(
            rrf_k=int(os.getenv("ATLASOPS_MULTIHOP_RRF_K", "60")),
            route_candidate_limit=int(
                os.getenv("ATLASOPS_MULTIHOP_ROUTE_LIMIT", "5")
            ),
            max_per_logical_document=int(
                os.getenv("ATLASOPS_MULTIHOP_MAX_PER_DOCUMENT", "1")
            ),
            max_routes=int(os.getenv("ATLASOPS_MULTIHOP_MAX_ROUTES", "4")),
        ),
    )


def get_conversational_retrieval_service(
    multihop: Annotated[
        MultiHopRetrievalService,
        Depends(get_multihop_retrieval_service),
    ],
) -> ConversationalRetrievalService:
    return ConversationalRetrievalService(multihop)


def get_qa_service(
    session: Annotated[Session, Depends(get_session)],
    client: Annotated[QdrantClient, Depends(get_qdrant_client)],
    embedder: Annotated[EmbeddingProvider, Depends(get_embedding_provider)],
    generator: Annotated[
        GenerationProvider,
        Depends(get_generation_provider),
    ],
) -> GroundedQAService:
    mode = os.getenv("ATLASOPS_QA_RETRIEVER", "conversation_multihop").strip().lower()
    dense = get_retrieval_service(session, client, embedder)
    selected: object
    if mode == "dense":
        selected = dense
    elif mode in {"hybrid", "hybrid_rerank", "multihop", "conversation_multihop"}:
        sparse = get_sparse_retrieval_service(session)
        hybrid = get_hybrid_retrieval_service(session, dense, sparse)
        if mode == "hybrid":
            selected = hybrid
        else:
            reranked = get_hybrid_rerank_service(hybrid, get_reranker_provider())
            if mode == "hybrid_rerank":
                selected = reranked
            else:
                multihop = get_multihop_retrieval_service(session, reranked)
                selected = (
                    multihop
                    if mode == "multihop"
                    else get_conversational_retrieval_service(multihop)
                )
    else:
        raise ValueError(f"unsupported QA retriever mode: {mode}")
    return GroundedQAService(
        selected,
        generator,
        max_context_chars=int(
            os.getenv("ATLASOPS_QA_MAX_CONTEXT_CHARS", "8000")
        ),
    )
