"""Bootstrap a local or remote AtlasOps database and Qdrant index with seed data."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from atlasops.chunking import ChunkKind, ParentChildChunker
from atlasops.config import load_project_dotenv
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
from atlasops.db.session import get_database_url, get_engine
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import EmbeddingProvider
from atlasops.parsing import parse_document
from atlasops.runtime import get_cached_embedding_provider, get_shared_qdrant_client
from atlasops.seed import SeedPack, load_seed_pack


@dataclass(frozen=True)
class BootstrapSummary:
    database_url: str
    collection_name: str
    embedding_provider: str
    tenants: int
    users: int
    revisions: int
    chunks: int
    indexed_chunks: int


def bootstrap_seed_data(
    *,
    session: Session,
    qdrant_client,
    embedder: EmbeddingProvider,
    collection_name: str,
    seed: SeedPack | None = None,
    database_url: str = "",
) -> BootstrapSummary:
    """Idempotently populate the seed corpus and index current revisions in Qdrant."""

    pack = seed or load_seed_pack()
    chunker = ParentChildChunker()

    for tenant in pack.tenants:
        existing_tenant = session.get(Tenant, tenant.tenant_id)
        if existing_tenant is None:
            session.add(Tenant(tenant_id=tenant.tenant_id, name=tenant.name))
            session.flush()
        for group in sorted(tenant.groups):
            if session.get(TenantGroup, (tenant.tenant_id, group)) is None:
                session.add(TenantGroup(tenant_id=tenant.tenant_id, group_name=group))
    session.flush()

    for user in pack.users:
        if session.get(User, (user.tenant_id, user.user_id)) is None:
            session.add(
                User(
                    tenant_id=user.tenant_id,
                    user_id=user.user_id,
                    display_name=user.display_name,
                    role=user.role,
                )
            )
            session.flush()
        for group in sorted(user.groups):
            if session.get(UserGroupMembership, (user.tenant_id, user.user_id, group)) is None:
                session.add(
                    UserGroupMembership(
                        tenant_id=user.tenant_id,
                        user_id=user.user_id,
                        group_name=group,
                    )
                )
    session.flush()

    for document in pack.documents:
        if session.get(LogicalDocument, (document.tenant_id, document.logical_document_id)) is None:
            session.add(
                LogicalDocument(
                    tenant_id=document.tenant_id,
                    logical_document_id=document.logical_document_id,
                )
            )
            session.flush()

        content = (pack.root / document.source_path).read_bytes()
        checksum = sha256(content).hexdigest()
        existing_revision = session.get(DocumentRevision, document.revision_id)
        if existing_revision is None:
            session.add(
                DocumentRevision(
                    revision_id=document.revision_id,
                    tenant_id=document.tenant_id,
                    logical_document_id=document.logical_document_id,
                    title=document.title,
                    source_path=document.source_path,
                    checksum=checksum,
                    is_current=document.is_current,
                    effective_from=document.effective_from,
                    effective_to=document.effective_to,
                )
            )
            session.flush()

        for group in sorted(document.acl_groups):
            acl_key = (document.tenant_id, document.revision_id, group)
            if session.get(RevisionAclGroup, acl_key) is None:
                session.add(
                    RevisionAclGroup(
                        tenant_id=document.tenant_id,
                        revision_id=document.revision_id,
                        group_name=group,
                    )
                )

        existing_chunks = int(
            session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(
                    DocumentChunk.tenant_id == document.tenant_id,
                    DocumentChunk.revision_id == document.revision_id,
                )
            )
            or 0
        )
        if existing_chunks == 0:
            parsed = parse_document(document.source_path, content)
            drafts = chunker.split(parsed)
            session.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.tenant_id == document.tenant_id,
                    DocumentChunk.revision_id == document.revision_id,
                )
            )
            parents = [
                DocumentChunk(
                    chunk_id=f"seed:{document.revision_id}:{draft.ordinal}",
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
                    chunk_id=f"seed:{document.revision_id}:{draft.ordinal}",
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
                        f"seed:{document.revision_id}:{draft.parent_ordinal}"
                        if draft.parent_ordinal is not None
                        else None
                    ),
                )
                for draft in drafts.chunks
                if draft.kind is ChunkKind.CHILD
            )
    session.commit()

    index = QdrantDenseIndex(
        qdrant_client,
        collection_name=collection_name,
        vector_size=embedder.dimension,
    )
    index_service = DenseIndexService(session, index, embedder)
    indexed_chunks = sum(
        result.indexed_chunks
        for tenant in pack.tenants
        for result in index_service.index_current_revisions(tenant.tenant_id)
    )

    total_chunks = int(session.scalar(select(func.count()).select_from(DocumentChunk)) or 0)
    return BootstrapSummary(
        database_url=database_url,
        collection_name=collection_name,
        embedding_provider=type(embedder).__name__,
        tenants=len(pack.tenants),
        users=len(pack.users),
        revisions=len(pack.documents),
        chunks=total_chunks,
        indexed_chunks=indexed_chunks,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Initialize AtlasOps database schema and seed corpus index.",
    )
    parser.add_argument(
        "--seed-root",
        type=Path,
        default=None,
        help="Optional path to seed data directory (defaults to data/seed).",
    )
    args = parser.parse_args()

    load_project_dotenv(force=True)
    database_url = get_database_url()
    engine = get_engine(database_url)
    Base.metadata.create_all(engine)

    embedder = get_cached_embedding_provider()
    qdrant_client = get_shared_qdrant_client()
    collection_name = os.getenv("ATLASOPS_QDRANT_COLLECTION", "atlasops_dense")
    seed = load_seed_pack(args.seed_root) if args.seed_root else load_seed_pack()

    with Session(engine) as session:
        summary = bootstrap_seed_data(
            session=session,
            qdrant_client=qdrant_client,
            embedder=embedder,
            collection_name=collection_name,
            seed=seed,
            database_url=database_url,
        )

    print(f"database: {summary.database_url}")
    print(f"collection: {summary.collection_name}")
    print(f"embedder: {summary.embedding_provider}")
    print(
        f"seeded: {summary.tenants} tenants, {summary.users} users, "
        f"{summary.revisions} revisions, {summary.chunks} chunks"
    )
    print(f"indexed child chunks in Qdrant: {summary.indexed_chunks}")


if __name__ == "__main__":
    main()
