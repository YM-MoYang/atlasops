"""Database engine and FastAPI session dependency."""

from __future__ import annotations

import os
from collections.abc import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session


def get_database_url() -> str:
    return os.getenv(
        "ATLASOPS_DATABASE_URL",
        "postgresql+psycopg://atlasops:atlasops@localhost:5432/atlasops",
    )


def get_engine() -> Engine:
    return create_engine(get_database_url(), pool_pre_ping=True)


def get_session() -> Generator[Session]:
    with Session(get_engine()) as session:
        yield session
