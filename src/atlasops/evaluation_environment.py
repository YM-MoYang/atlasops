"""Isolated database, corpus, and Qdrant fixture for seed evaluation."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.chunking import ChunkKind, ParentChildChunker
from atlasops.db.models import (
    Base,
    DocumentChunk,
    DocumentRevision,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
    User,
    UserGroupMembership,
)
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import EmbeddingProvider
from atlasops.hybrid import HybridRetrievalConfig, HybridRetrievalService
from atlasops.multihop import (
    MultiHopRetrievalConfig,
    MultiHopRetrievalService,
)
from atlasops.parsing import parse_document
from atlasops.reranking import (
    LexicalCrossEncoderReranker,
    RerankerProvider,
    RerankRetrievalConfig,
    RerankRetrievalService,
)
from atlasops.retrieval import DenseRetrievalService
from atlasops.seed import SeedPack
from atlasops.sparse import BM25SparseIndex, SparseIndexService, SparseRetrievalService


@dataclass(frozen=True)
class EvaluationEnvironment:
    session: Session
    client: QdrantClient
    retrievers: dict[str, object]


def prepare_evaluation_environment(
    seed: SeedPack,
    *,
    embedder: EmbeddingProvider,
    collection_name: str,
    min_score: float,
    sparse_min_score: float,
    rerank_min_score: float,
    reranker: RerankerProvider | None = None,
    hybrid_config: HybridRetrievalConfig | None = None,
    multihop_config: MultiHopRetrievalConfig | None = None,
) -> EvaluationEnvironment:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    client = QdrantClient(":memory:")
    chunker = ParentChildChunker()

    try:
        for tenant in seed.tenants:
            session.add(Tenant(tenant_id=tenant.tenant_id, name=tenant.name))
            session.flush()
            session.add_all(
                TenantGroup(tenant_id=tenant.tenant_id, group_name=group)
                for group in sorted(tenant.groups)
            )
        session.flush()

        for user in seed.users:
            session.add(
                User(
                    tenant_id=user.tenant_id,
                    user_id=user.user_id,
                    display_name=user.display_name,
                    role=user.role,
                )
            )
            session.flush()
            session.add_all(
                UserGroupMembership(
                    tenant_id=user.tenant_id,
                    user_id=user.user_id,
                    group_name=group,
                )
                for group in sorted(user.groups)
            )

        for document in seed.documents:
            logical = session.get(
                LogicalDocument,
                (document.tenant_id, document.logical_document_id),
            )
            if logical is None:
                logical = LogicalDocument(
                    tenant_id=document.tenant_id,
                    logical_document_id=document.logical_document_id,
                )
                session.add(logical)
                session.flush()

            content = (seed.root / document.source_path).read_bytes()
            parsed = parse_document(document.source_path, content)
            drafts = chunker.split(parsed)
            revision = DocumentRevision(
                revision_id=document.revision_id,
                tenant_id=document.tenant_id,
                logical_document_id=document.logical_document_id,
                title=document.title,
                source_path=document.source_path,
                checksum=sha256(content).hexdigest(),
                is_current=document.is_current,
                effective_from=document.effective_from,
                effective_to=document.effective_to,
            )
            session.add(revision)
            session.flush()
            session.add_all(
                RevisionAclGroup(
                    tenant_id=document.tenant_id,
                    revision_id=document.revision_id,
                    group_name=group,
                )
                for group in sorted(document.acl_groups)
            )
            parents = [
                DocumentChunk(
                    chunk_id=f"eval:{document.revision_id}:{draft.ordinal}",
                    tenant_id=document.tenant_id,
                    revision_id=document.revision_id,
                    ordinal=draft.ordinal,
                    content=draft.content,
                    token_count=draft.token_count,
                    chunk_kind=ChunkKind.PARENT.value,
                    page_start=draft.page_start,
                    page_end=draft.page_end,
                    heading_path=list(draft.heading_path),
                )
                for draft in drafts.chunks
                if draft.kind is ChunkKind.PARENT
            ]
            session.add_all(parents)
            session.flush()
            session.add_all(
                DocumentChunk(
                    chunk_id=f"eval:{document.revision_id}:{draft.ordinal}",
                    tenant_id=document.tenant_id,
                    revision_id=document.revision_id,
                    ordinal=draft.ordinal,
                    content=draft.content,
                    token_count=draft.token_count,
                    chunk_kind=ChunkKind.CHILD.value,
                    page_start=draft.page_start,
                    page_end=draft.page_end,
                    heading_path=list(draft.heading_path),
                    parent_chunk_id=(
                        f"eval:{document.revision_id}:{draft.parent_ordinal}"
                        if draft.parent_ordinal is not None
                        else None
                    ),
                )
                for draft in drafts.chunks
                if draft.kind is ChunkKind.CHILD
            )
        session.commit()

        index = QdrantDenseIndex(
            client,
            collection_name=collection_name,
            vector_size=embedder.dimension,
        )
        index_service = DenseIndexService(session, index, embedder)
        for tenant in seed.tenants:
            index_service.index_current_revisions(tenant.tenant_id)
        dense_retrieval = DenseRetrievalService(
            session,
            index,
            embedder,
            min_score=min_score,
        )
        sparse_index = BM25SparseIndex()
        sparse_index_service = SparseIndexService(session, sparse_index)
        for tenant in seed.tenants:
            sparse_index_service.index_current_revisions(tenant.tenant_id)
        sparse_retrieval = SparseRetrievalService(
            sparse_index,
            minimum_score=sparse_min_score,
        )
        hybrid_retrieval = HybridRetrievalService(
            session,
            dense_retrieval,
            sparse_retrieval,
            config=hybrid_config,
        )
        reranked_retrieval = RerankRetrievalService(
            hybrid_retrieval,
            reranker or LexicalCrossEncoderReranker(),
            config=RerankRetrievalConfig(
                candidate_limit=20,
                minimum_score=rerank_min_score,
                max_per_logical_document=2,
            ),
        )
        multihop_retrieval = MultiHopRetrievalService(
            reranked_retrieval,
            config=multihop_config,
            session=session,
        )
        return EvaluationEnvironment(
            session=session,
            client=client,
            retrievers={
                "dense": dense_retrieval,
                "sparse": sparse_retrieval,
                "hybrid": hybrid_retrieval,
                "hybrid_rerank": reranked_retrieval,
                "multihop": multihop_retrieval,
            },
        )
    except Exception:
        session.close()
        client.close()
        engine.dispose()
        raise

