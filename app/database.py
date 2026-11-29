"""Engine, session factory and schema bootstrap."""

from __future__ import annotations

import logging

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

log = logging.getLogger("dubicars.db")

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    """Create missing tables, then add missing columns/indexes safely."""
    from app import models  # noqa: F401  (register mappers)
    from app.migrations import apply_migrations

    Base.metadata.create_all(bind=engine)
    applied = apply_migrations(engine, Base)
    if applied:
        log.info("%d schema change(s) applied", len(applied))


class DatabaseUnavailable(RuntimeError):
    """Raised when PostgreSQL cannot be reached."""


def check_database() -> None:
    """Fail fast with an actionable message when the database is unreachable."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise DatabaseUnavailable(
            "Cannot connect to PostgreSQL. Check DATABASE_URL in .env "
            f"({settings.masked_database_url()}) and that the server is running."
        ) from exc
