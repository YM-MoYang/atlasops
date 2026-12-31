"""Persistent database-backed ingestion worker with crash recovery."""

from __future__ import annotations

import argparse
import os
import signal
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.config import load_project_dotenv
from atlasops.db.models import IngestionJob, IngestionStatus
from atlasops.db.session import get_database_url, get_engine
from atlasops.ingestion import IngestionWorker, RevisionPublisher, _dense_revision_publisher
from atlasops.metrics import METRICS
from atlasops.sparse_cache import invalidate_sparse_cache
from atlasops.storage import LocalObjectStore, ObjectStore


class DatabaseJobDispatcher:
    """Durable dispatcher that relies on persisted queued IngestionJob rows."""

    def enqueue(self, job_id: str) -> None:  # noqa: ARG002
        return None


def recover_stale_running_jobs(
    session: Session,
    *,
    stale_after_seconds: int = 300,
    now: datetime | None = None,
) -> int:
    """Re-queue ingestion jobs left stuck in running state after a worker crash."""

    current = now or datetime.now(UTC)
    cutoff = current - timedelta(seconds=stale_after_seconds)
    running_jobs = list(
        session.scalars(
            select(IngestionJob).where(IngestionJob.status == IngestionStatus.RUNNING)
        ).all()
    )
    recovered = 0
    for job in running_jobs:
        started = job.started_at
        if started is None:
            continue
        started_utc = (
            started.replace(tzinfo=UTC)
            if started.tzinfo is None
            else started.astimezone(UTC)
        )
        if started_utc <= cutoff:
            job.status = IngestionStatus.QUEUED
            job.error_message = "re-queued after stale running timeout"
            recovered += 1
    if recovered:
        session.commit()
        METRICS.inc("atlasops_worker_jobs_total", amount=recovered, status="recovered")
    return recovered


def process_next_queued_job(
    session: Session,
    object_store: ObjectStore,
    *,
    revision_publisher: RevisionPublisher | None = None,
    max_attempts: int = 3,
) -> IngestionJob | None:
    """Claim and process the oldest queued ingestion job."""

    job = session.scalar(
        select(IngestionJob)
        .where(
            IngestionJob.status == IngestionStatus.QUEUED,
            IngestionJob.attempts < max_attempts,
        )
        .order_by(IngestionJob.created_at.asc())
        .limit(1)
    )
    if job is None:
        return None
    worker = IngestionWorker(
        session,
        object_store,
        revision_publisher=revision_publisher,
    )
    processed = worker.process(job.job_id)
    METRICS.inc("atlasops_worker_jobs_total", status=processed.status.value)
    if processed.status is IngestionStatus.SUCCEEDED:
        invalidate_sparse_cache()
    return processed


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AtlasOps persistent ingestion worker.")
    parser.add_argument("--once", action="store_true", help="Drain queued jobs once and exit.")
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--stale-after-seconds", type=int, default=300)
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args()

    load_project_dotenv(force=True)
    engine = get_engine(get_database_url())
    store = LocalObjectStore(Path(os.getenv("ATLASOPS_STORAGE_DIR", "local/storage")).resolve())
    publisher = _dense_revision_publisher()

    running = {"active": True}

    def _handle_stop(_signum: int, _frame: object) -> None:
        running["active"] = False

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    while running["active"]:
        with Session(engine) as session:
            recover_stale_running_jobs(
                session,
                stale_after_seconds=args.stale_after_seconds,
            )
            processed = process_next_queued_job(
                session,
                store,
                revision_publisher=publisher,
                max_attempts=args.max_attempts,
            )
        if processed is not None:
            print(
                f"[worker] job={processed.job_id} status={processed.status.value} "
                f"attempts={processed.attempts}",
                flush=True,
            )
            continue
        if args.once:
            break
        time.sleep(max(0.1, args.poll_interval))


if __name__ == "__main__":
    main()
