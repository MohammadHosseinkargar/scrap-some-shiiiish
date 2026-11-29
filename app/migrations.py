"""Backward-compatible schema migrations.

No Alembic: the migration is idempotent and only ever *adds* columns and
indexes. Existing rows and values are left untouched, so an installation that
was created with the previous version of ``app/models.py`` keeps working.

Run standalone with::

    python -m app.migrations
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase

log = logging.getLogger("dubicars.migrations")


def apply_migrations(engine: Engine, base: type[DeclarativeBase]) -> list[str]:
    """Add any column/index declared in the models but missing in the database."""
    applied: list[str] = []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    dialect = engine.dialect.name

    for table in base.metadata.sorted_tables:
        if table.name not in existing_tables:
            # create_all() already handled brand new tables.
            continue

        present_columns = {col["name"] for col in inspector.get_columns(table.name)}
        missing = [col for col in table.columns if col.name not in present_columns]
        if not missing:
            continue

        for column in missing:
            col_type = column.type.compile(dialect=engine.dialect)
            # New columns are always added as nullable to keep existing rows valid.
            ddl = (
                f'ALTER TABLE "{table.name}" '
                f'ADD COLUMN "{column.name}" {col_type}'
            )
            try:
                with engine.begin() as connection:
                    connection.execute(text(ddl))
                applied.append(f"{table.name}.{column.name} added")
                log.info("%s.%s added", table.name, column.name)
            except SQLAlchemyError as exc:
                log.error("could not add %s.%s: %s", table.name, column.name, exc)

    # Indexes are created separately so new indexes on existing tables appear too.
    for table in base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        present_indexes = {index["name"] for index in inspector.get_indexes(table.name)}
        for index in sorted(table.indexes, key=lambda i: i.name or ""):
            if index.name in present_indexes:
                continue
            try:
                index.create(bind=engine, checkfirst=True)
                applied.append(f"index {index.name} created")
                log.info("index %s created", index.name)
            except SQLAlchemyError as exc:
                log.warning("could not create index %s: %s", index.name, exc)

    return applied


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from app.database import Base, engine, init_db

    init_db()
    print(f"Migration finished: {Base.metadata.tables.keys()} on {engine.dialect.name}")


if __name__ == "__main__":
    main()
