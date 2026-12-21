"""Shared API dependencies."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import BackgroundTasks

from atlasops.db.session import get_database_url
from atlasops.ingestion import JobDispatcher, run_ingestion_job
from atlasops.storage import LocalObjectStore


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
    return BackgroundJobDispatcher(
        background_tasks,
        database_url=get_database_url(),
        storage_root=str(
            Path(os.getenv("ATLASOPS_STORAGE_DIR", "local/storage")).resolve()
        ),
    )

