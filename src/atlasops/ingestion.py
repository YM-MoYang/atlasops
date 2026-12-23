"""Retryable ingestion worker and task state transitions."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.chunking import ChunkKind, ParentChildChunker
from atlasops.db.models import (
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    IngestionStatus,
)
from atlasops.db.session import get_database_url
from atlasops.parsing import parse_document
from atlasops.storage import LocalObjectStore, ObjectStore

RevisionPublisher = Callable[[Session, DocumentRevision], None]


class JobNotFoundError(LookupError):
    """Raised when a job does not exist in the caller's tenant."""


class JobStateError(ValueError):
    """Raised when a job cannot perform the requested transition."""


class JobDispatcher(Protocol):
    def enqueue(self, job_id: str) -> None: ...


class IngestionWorker:
    def __init__(
        self,
        session: Session,
        object_store: ObjectStore,
        chunker: ParentChildChunker | None = None,
        revision_publisher: RevisionPublisher | None = None,
    ) -> None:
        self.session = session
        self.object_store = object_store
        self.chunker = chunker or ParentChildChunker()
        self.revision_publisher = revision_publisher

    def process(self, job_id: str) -> IngestionJob:
        job = self.session.get(IngestionJob, job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        if job.status is IngestionStatus.SUCCEEDED:
            return job

        revision = self.session.get(DocumentRevision, job.revision_id)
        if revision is None or revision.tenant_id != job.tenant_id:
            raise JobStateError("job references a missing or invalid revision")

        now = datetime.now(UTC)
        job.status = IngestionStatus.RUNNING
        job.attempts += 1
        job.started_at = now
        job.completed_at = None
        job.error_message = None
        self.session.commit()

        try:
            content = self.object_store.get(revision.source_path)
            parsed = parse_document(Path(revision.source_path).name, content)
            result = self.chunker.split(parsed)

            self.session.execute(
                delete(DocumentChunk).where(
                    DocumentChunk.tenant_id == revision.tenant_id,
                    DocumentChunk.revision_id == revision.revision_id,
                )
            )
            parents = [
                DocumentChunk(
                    chunk_id=f"{revision.revision_id}:{draft.ordinal}",
                    tenant_id=revision.tenant_id,
                    revision_id=revision.revision_id,
                    ordinal=draft.ordinal,
                    content=draft.content,
                    token_count=draft.token_count,
                    chunk_kind=ChunkKind.PARENT.value,
                    page_start=draft.page_start,
                    page_end=draft.page_end,
                    heading_path=list(draft.heading_path),
                )
                for draft in result.chunks
                if draft.kind is ChunkKind.PARENT
            ]
            self.session.add_all(parents)
            self.session.flush()
            children = [
                DocumentChunk(
                    chunk_id=f"{revision.revision_id}:{draft.ordinal}",
                    tenant_id=revision.tenant_id,
                    revision_id=revision.revision_id,
                    ordinal=draft.ordinal,
                    content=draft.content,
                    token_count=draft.token_count,
                    chunk_kind=ChunkKind.CHILD.value,
                    page_start=draft.page_start,
                    page_end=draft.page_end,
                    heading_path=list(draft.heading_path),
                    parent_chunk_id=(
                        f"{revision.revision_id}:{draft.parent_ordinal}"
                        if draft.parent_ordinal is not None
                        else None
                    ),
                )
                for draft in result.chunks
                if draft.kind is ChunkKind.CHILD
            ]
            self.session.add_all(children)
            self.session.flush()
            if revision.is_current and self.revision_publisher is not None:
                self.revision_publisher(self.session, revision)
            job = self.session.get(IngestionJob, job_id)
            if job is None:
                raise JobStateError("job disappeared during processing")
            job.status = IngestionStatus.SUCCEEDED
            job.completed_at = datetime.now(UTC)
            self.session.commit()
            self.session.refresh(job)
            return job
        except Exception as error:
            self.session.rollback()
            failed_job = self.session.get(IngestionJob, job_id)
            if failed_job is None:
                raise
            failed_job.status = IngestionStatus.FAILED
            failed_job.error_message = str(error)[:2000]
            failed_job.completed_at = datetime.now(UTC)
            self.session.commit()
            self.session.refresh(failed_job)
            return failed_job


def retry_job(session: Session, context: UserContext, job_id: str) -> IngestionJob:
    job = session.get(IngestionJob, job_id)
    if job is None or job.tenant_id != context.tenant_id:
        raise JobNotFoundError(job_id)
    if job.status is not IngestionStatus.FAILED:
        raise JobStateError("only failed ingestion jobs can be retried")
    job.status = IngestionStatus.QUEUED
    job.error_message = None
    job.completed_at = None
    session.commit()
    session.refresh(job)
    return job


def get_job(session: Session, context: UserContext, job_id: str) -> IngestionJob:
    job = session.get(IngestionJob, job_id)
    if job is None or job.tenant_id != context.tenant_id:
        raise JobNotFoundError(job_id)
    return job


def run_ingestion_job(
    job_id: str,
    *,
    database_url: str | None = None,
    storage_root: str | None = None,
) -> None:
    engine = create_engine(database_url or get_database_url(), pool_pre_ping=True)
    store = LocalObjectStore(Path(storage_root or "local/storage"))
    publisher, close_publisher = _dense_revision_publisher()
    try:
        with Session(engine) as session:
            IngestionWorker(
                session,
                store,
                revision_publisher=publisher,
            ).process(job_id)
    finally:
        close_publisher()
        engine.dispose()


def _dense_revision_publisher() -> tuple[RevisionPublisher, Callable[[], None]]:
    state: dict[str, object] = {}

    def publish(session: Session, revision: DocumentRevision) -> None:
        if not revision.is_current:
            return
        service = state.get("service")
        if service is None:
            from qdrant_client import QdrantClient

            from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
            from atlasops.embedding import embedding_provider_from_environment

            embedder = embedding_provider_from_environment()
            qdrant_url = os.getenv("ATLASOPS_QDRANT_URL")
            client = (
                QdrantClient(url=qdrant_url)
                if qdrant_url
                else QdrantClient(
                    path=str(
                        Path(
                            os.getenv(
                                "ATLASOPS_QDRANT_PATH",
                                "local/qdrant",
                            )
                        ).resolve()
                    )
                )
            )
            index = QdrantDenseIndex(
                client,
                collection_name=os.getenv(
                    "ATLASOPS_QDRANT_COLLECTION",
                    "atlasops_dense",
                ),
                vector_size=embedder.dimension,
            )
            service = DenseIndexService(session, index, embedder)
            state["service"] = service
            state["client"] = client
        service.index_revision(revision.tenant_id, revision.revision_id)

    def close() -> None:
        client = state.get("client")
        if client is not None:
            client.close()

    return publish, close

