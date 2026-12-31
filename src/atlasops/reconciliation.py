"""Database-to-Qdrant index reconciliation and drift repair."""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from dataclasses import asdict, dataclass

from qdrant_client.http import models as qmodels
from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.config import load_project_dotenv
from atlasops.db.models import DocumentChunk, DocumentRevision, Tenant
from atlasops.db.session import get_database_url, get_engine
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.runtime import get_cached_embedding_provider, get_shared_qdrant_client
from atlasops.sparse_cache import invalidate_sparse_cache


@dataclass(frozen=True)
class ReconcileSummary:
    tenant_id: str
    db_current_revisions: int
    db_child_chunks: int
    qdrant_points_before: int
    missing_revisions: tuple[str, ...]
    stale_revisions: tuple[str, ...]
    reindexed_revisions: int
    deleted_stale_revisions: int
    repaired: bool

    @property
    def drift_detected(self) -> bool:
        return bool(self.missing_revisions or self.stale_revisions)


def reconcile_tenant_index(
    session: Session,
    dense_index: DenseIndexService,
    *,
    tenant_id: str,
    repair: bool = True,
) -> ReconcileSummary:
    """Compare authoritative DB current revisions against Qdrant points for a tenant."""

    current_revisions = list(
        session.scalars(
            select(DocumentRevision.revision_id).where(
                DocumentRevision.tenant_id == tenant_id,
                DocumentRevision.is_current.is_(True),
            )
        ).all()
    )
    db_chunks_by_rev: dict[str, set[str]] = defaultdict(set)
    if current_revisions:
        rows = session.execute(
            select(DocumentChunk.revision_id, DocumentChunk.chunk_id).where(
                DocumentChunk.tenant_id == tenant_id,
                DocumentChunk.revision_id.in_(current_revisions),
                DocumentChunk.chunk_kind == "child",
            )
        ).all()
        for rev_id, chunk_id in rows:
            db_chunks_by_rev[str(rev_id)].add(str(chunk_id))

    qdrant_chunks_by_rev, total_points = _scan_qdrant_tenant_revisions(
        dense_index.index,
        tenant_id=tenant_id,
    )

    authoritative_revs = set(db_chunks_by_rev)
    stale_revs = sorted(set(qdrant_chunks_by_rev) - authoritative_revs)
    missing_revs = sorted(
        rev_id
        for rev_id, expected_chunks in db_chunks_by_rev.items()
        if qdrant_chunks_by_rev.get(rev_id, set()) != expected_chunks
    )

    deleted_stale = 0
    reindexed = 0
    if repair:
        for rev_id in stale_revs:
            dense_index.delete_revision(tenant_id, rev_id)
            deleted_stale += 1
        for rev_id in missing_revs:
            dense_index.index_revision(tenant_id, rev_id)
            reindexed += 1
        if deleted_stale or reindexed:
            invalidate_sparse_cache()

    return ReconcileSummary(
        tenant_id=tenant_id,
        db_current_revisions=len(authoritative_revs),
        db_child_chunks=sum(len(c) for c in db_chunks_by_rev.values()),
        qdrant_points_before=total_points,
        missing_revisions=tuple(missing_revs),
        stale_revisions=tuple(stale_revs),
        reindexed_revisions=reindexed,
        deleted_stale_revisions=deleted_stale,
        repaired=repair,
    )


def _scan_qdrant_tenant_revisions(
    index: QdrantDenseIndex,
    *,
    tenant_id: str,
) -> tuple[dict[str, set[str]], int]:
    if not index.client.collection_exists(index.collection_name):
        return {}, 0
    by_rev: dict[str, set[str]] = defaultdict(set)
    total = 0
    offset = None
    tenant_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="tenant_id",
                match=qmodels.MatchValue(value=tenant_id),
            )
        ]
    )
    while True:
        points, offset = index.client.scroll(
            collection_name=index.collection_name,
            scroll_filter=tenant_filter,
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for point in points:
            total += 1
            payload = point.payload or {}
            rev_id = str(payload.get("revision_id", ""))
            chunk_id = str(payload.get("chunk_id", ""))
            if rev_id:
                by_rev[rev_id].add(chunk_id)
        if offset is None:
            break
    return by_rev, total


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconcile AtlasOps DB and Qdrant indexes.")
    parser.add_argument("--tenant", type=str, default=None)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    load_project_dotenv(force=True)
    engine = get_engine(get_database_url())
    embedder = get_cached_embedding_provider()
    client = get_shared_qdrant_client()
    qdrant_index = QdrantDenseIndex(
        client,
        collection_name=os.getenv("ATLASOPS_QDRANT_COLLECTION", "atlasops_dense"),
        vector_size=embedder.dimension,
    )
    summaries: list[dict[str, object]] = []
    with Session(engine) as session:
        dense_index = DenseIndexService(session, qdrant_index, embedder)
        tenant_ids = (
            [args.tenant]
            if args.tenant
            else list(session.scalars(select(Tenant.tenant_id)).all())
        )
        for tenant_id in tenant_ids:
            summary = reconcile_tenant_index(
                session,
                dense_index,
                tenant_id=tenant_id,
                repair=not args.check_only,
            )
            item = asdict(summary)
            item["drift_detected"] = summary.drift_detected
            summaries.append(item)
    print(json.dumps(summaries, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
