from __future__ import annotations

from sqlalchemy import create_engine, inspect, text

import app.models  # noqa: F401
from app.database import Base
from app.migrations import apply_migrations

LEGACY_SCHEMA = """
CREATE TABLE cars (
    id INTEGER PRIMARY KEY,
    source VARCHAR(40) NOT NULL,
    listing_url VARCHAR(1000) NOT NULL UNIQUE,
    source_id VARCHAR(120),
    title VARCHAR(500),
    make VARCHAR(120),
    model VARCHAR(160),
    year INTEGER,
    price NUMERIC(14, 2),
    currency VARCHAR(8),
    mileage_km INTEGER,
    transmission VARCHAR(80),
    fuel_type VARCHAR(80),
    body_type VARCHAR(80),
    location VARCHAR(160),
    description TEXT,
    image_urls JSON,
    raw_data JSON,
    first_seen_at DATETIME,
    last_seen_at DATETIME
)
"""


def test_migration_adds_columns_and_keeps_rows(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as connection:
        connection.execute(text(LEGACY_SCHEMA))
        connection.execute(
            text(
                "INSERT INTO cars (id, source, listing_url, title, price, image_urls) "
                "VALUES (1, 'dubicars', 'https://www.dubicars.com/a-car-1.html', "
                "'Existing car', 1000, '[\"https://cdn.dubicars.com/1.jpg\"]')"
            )
        )

    Base.metadata.create_all(bind=engine)  # adds the new tables only
    changes = apply_migrations(engine, Base)

    columns = {column["name"] for column in inspect(engine).get_columns("cars")}
    for expected in (
        "exterior_color",
        "interior_color",
        "engine_capacity",
        "cylinders",
        "horsepower",
        "specifications",
        "dealer_name",
        "dealer_phone",
        "dealer_info",
        "listing_status",
        "published_at",
        "last_checked_at",
    ):
        assert expected in columns

    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT title, price, image_urls FROM cars WHERE id = 1")
        ).one()
    assert row.title == "Existing car"
    assert float(row.price) == 1000.0
    assert "1.jpg" in row.image_urls

    assert any("exterior_color" in change for change in changes)

    # Running it twice must be a no-op, never an error.
    assert apply_migrations(engine, Base) == []
