"""Dense child-chunk indexing backed by Qdrant."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient
from qdrant_client.models import (
    DatetimeRange,
    Distance,
    FieldCondition,
    Filter,
    IsNullCondition,
    MatchAny,
    MatchValue,
    PayloadField,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import RetrievalScope
from atlasops.db.models import (
    DocumentChunk,
    DocumentRevision,
    RevisionAclGroup,
)
from atlasops.embedding import EmbeddingProvider


@dataclass(frozen=True)
class DensePoint:
    point_id: str
    vector: list[float]
    payload: dict[str, Any]


@dataclass(frozen=True)
class DenseIndexResult:
    tenant_id: str
    revision_id: str
    indexed_chunks: int
    batches: int


@dataclass(frozen=True)
class DenseSearchHit:
    point_id: str
    score: float
    payload: dict[str, Any]


class QdrantDenseIndex:
    def __init__(
        self,
        client: QdrantClient,
        *,
        collection_name: str,
        vector_size: int,
    ) -> None:
        self.client = client
        self.collection_name = collection_name
        self.vector_size = vector_size
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        existing = {
            collection.name
            for collection in self.client.get_collections().collections
        }
        if self.collection_name not in existing:
            self.client.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.vector_size,
                    distance=Distance.COSINE,
                ),
            )
        for field_name in (
            "tenant_id",
            "acl_groups",
            "revision_id",
            "logical_document_id",
            "chunk_kind",
        ):
            self.client.create_payload_index(
                collection_name=self.collection_name,
                field_name=field_name,
                field_schema=PayloadSchemaType.KEYWORD,
            )
        self.client.create_payload_index(
            collection_name=self.collection_name,
            field_name="is_current",
            field_schema=PayloadSchemaType.BOOL,
        )

    def upsert(self, points: list[DensePoint]) -> None:
        if not points:
            return
        self.client.upsert(
            collection_name=self.collection_name,
            points=[
                PointStruct(
                    id=point.point_id,
                    vector=point.vector,
                    payload=point.payload,
                )
                for point in points
            ],
            wait=True,
        )

    def delete_revision(self, tenant_id: str, revision_id: str) -> None:
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="tenant_id",
                        match=MatchValue(value=tenant_id),
                    ),
                    FieldCondition(
                        key="revision_id",
                        match=MatchValue(value=revision_id),
                    ),
                ]
            ),
            wait=True,
        )

    def delete_other_revisions(
        self,
        *,
        tenant_id: str,
        logical_document_id: str,
        keep_revision_id: str,
    ) -> None:
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="tenant_id",
                        match=MatchValue(value=tenant_id),
                    ),
                    FieldCondition(
                        key="logical_document_id",
                        match=MatchValue(value=logical_document_id),
                    ),
                ],
                must_not=[
                    FieldCondition(
                        key="revision_id",
                        match=MatchValue(value=keep_revision_id),
                    )
                ],
            ),
            wait=True,
        )

    def delete_document(self, tenant_id: str, logical_document_id: str) -> None:
        self.client.delete(
            collection_name=self.collection_name,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="tenant_id",
                        match=MatchValue(value=tenant_id),
                    ),
                    FieldCondition(
                        key="logical_document_id",
                        match=MatchValue(value=logical_document_id),
                    ),
                ]
            ),
            wait=True,
        )

    def search(
        self,
        scope: RetrievalScope,
        *,
        query_vector: list[float],
        limit: int,
        score_threshold: float | None = None,
    ) -> list[DenseSearchHit]:
        if not scope.allowed_groups:
            return []
        if limit <= 0:
            raise ValueError("retrieval limit must be positive")

        effective_from_filter = Filter(
            should=[
                IsNullCondition(
                    is_null=PayloadField(key="effective_from"),
                ),
                FieldCondition(
                    key="effective_from",
                    range=DatetimeRange(lte=scope.as_of),
                ),
            ]
        )
        effective_to_filter = Filter(
            should=[
                IsNullCondition(
                    is_null=PayloadField(key="effective_to"),
                ),
                FieldCondition(
                    key="effective_to",
                    range=DatetimeRange(gt=scope.as_of),
                ),
            ]
        )
        query_filter = Filter(
            must=[
                FieldCondition(
                    key="tenant_id",
                    match=MatchValue(value=scope.tenant_id),
                ),
                FieldCondition(
                    key="chunk_kind",
                    match=MatchValue(value="child"),
                ),
                FieldCondition(
                    key="is_current",
                    match=MatchValue(value=True),
                ),
                FieldCondition(
                    key="acl_groups",
                    match=MatchAny(any=sorted(scope.allowed_groups)),
                ),
                effective_from_filter,
                effective_to_filter,
            ]
        )
        response = self.client.query_points(
            collection_name=self.collection_name,
            query=query_vector,
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
            with_vectors=False,
            score_threshold=score_threshold,
        )
        return [
            DenseSearchHit(
                point_id=str(point.id),
                score=float(point.score),
                payload=dict(point.payload or {}),
            )
            for point in response.points
        ]


class DenseIndexService:
    def __init__(
        self,
        session: Session,
        index: QdrantDenseIndex,
        embedder: EmbeddingProvider,
        *,
        batch_size: int = 64,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.session = session
        self.index = index
        self.embedder = embedder
        self.batch_size = batch_size

    def index_revision(self, tenant_id: str, revision_id: str) -> DenseIndexResult:
        revision = self.session.get(DocumentRevision, revision_id)
        if revision is None or revision.tenant_id != tenant_id:
            raise ValueError("revision does not exist in the requested tenant")
        if not revision.is_current:
            raise ValueError("only the current revision can be indexed")

        chunks = self.session.scalars(
            select(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                DocumentChunk.revision_id == revision_id,
                DocumentChunk.chunk_kind == "child",
            )
            .order_by(DocumentChunk.ordinal)
        ).all()
        if not chunks:
            raise ValueError("revision has no child chunks to index")

        acl_groups = sorted(
            self.session.scalars(
                select(RevisionAclGroup.group_name).where(
                    RevisionAclGroup.tenant_id == tenant_id,
                    RevisionAclGroup.revision_id == revision_id,
                )
            ).all()
        )
        if not acl_groups:
            raise ValueError("revision has no ACL groups")

        index_texts = [
            " ".join([*chunk.heading_path, chunk.content])
            for chunk in chunks
        ]
        vectors = self.embedder.embed_documents(index_texts)
        if len(vectors) != len(chunks):
            raise ValueError("embedding provider returned a mismatched vector count")

        points = [
            DensePoint(
                point_id=str(
                    uuid5(
                        NAMESPACE_URL,
                        f"atlasops/{tenant_id}/{revision_id}/{chunk.chunk_id}",
                    )
                ),
                vector=vector,
                payload={
                    "tenant_id": tenant_id,
                    "logical_document_id": revision.logical_document_id,
                    "revision_id": revision.revision_id,
                    "chunk_id": chunk.chunk_id,
                    "parent_chunk_id": chunk.parent_chunk_id,
                    "chunk_kind": chunk.chunk_kind,
                    "ordinal": chunk.ordinal,
                    "text": chunk.content,
                    "token_count": chunk.token_count,
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "heading_path": chunk.heading_path,
                    "acl_groups": acl_groups,
                    "is_current": revision.is_current,
                    "effective_from": (
                        revision.effective_from.isoformat()
                        if revision.effective_from
                        else None
                    ),
                    "effective_to": (
                        revision.effective_to.isoformat()
                        if revision.effective_to
                        else None
                    ),
                },
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]

        self.index.delete_other_revisions(
            tenant_id=tenant_id,
            logical_document_id=revision.logical_document_id,
            keep_revision_id=revision.revision_id,
        )
        batches = 0
        for start in range(0, len(points), self.batch_size):
            self.index.upsert(points[start : start + self.batch_size])
            batches += 1
        return DenseIndexResult(
            tenant_id=tenant_id,
            revision_id=revision_id,
            indexed_chunks=len(points),
            batches=batches,
        )

    def index_current_revisions(self, tenant_id: str) -> list[DenseIndexResult]:
        revisions = self.session.scalars(
            select(DocumentRevision)
            .join(
                DocumentChunk,
                (DocumentChunk.tenant_id == DocumentRevision.tenant_id)
                & (DocumentChunk.revision_id == DocumentRevision.revision_id),
            )
            .where(
                DocumentRevision.tenant_id == tenant_id,
                DocumentRevision.is_current.is_(True),
                DocumentChunk.chunk_kind == "child",
            )
            .distinct()
            .order_by(DocumentRevision.revision_id)
        ).all()
        return [
            self.index_revision(tenant_id, revision.revision_id)
            for revision in revisions
        ]

    def delete_revision(self, tenant_id: str, revision_id: str) -> None:
        self.index.delete_revision(tenant_id, revision_id)

    def delete_document(self, tenant_id: str, logical_document_id: str) -> None:
        self.index.delete_document(tenant_id, logical_document_id)

