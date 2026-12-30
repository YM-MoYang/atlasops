"""Database engine and session helpers."""

from __future__ import annotations

import os
from collections.abc import Generator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


def get_database_url() -> str:
    return os.getenv(
        "ATLASOPS_DATABASE_URL",
        "postgresql+psycopg://atlasops:atlasops@localhost:5432/atlasops",
    )


def _prepare_sqlite_path(database_url: str) -> None:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return
    if not url.database or url.database == ":memory:":
        return
    Path(url.database).expanduser().resolve().parent.mkdir(
        parents=True,
        exist_ok=True,
    )


@lru_cache(maxsize=8)
def _cached_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    kwargs: dict[str, object] = {"pool_pre_ping": True}
    if url.get_backend_name() == "sqlite":
        _prepare_sqlite_path(database_url)
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(database_url, **kwargs)
    if url.get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def get_engine(database_url: str | None = None) -> Engine:
    return _cached_engine(database_url or get_database_url())


def clear_engine_cache() -> None:
    _cached_engine.cache_clear()


def get_session() -> Generator[Session]:
    with Session(get_engine()) as session:
        yield session
