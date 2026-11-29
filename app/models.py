"""Database models.

``Car`` keeps every column from the original schema; new columns are nullable so
existing rows remain valid. ``ScrapeRun`` / ``ScrapeTask`` back the persistent
run limiter and the resumable work queue.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Car(Base):
    __tablename__ = "cars"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40), default="dubicars", nullable=False)
    listing_url: Mapped[str] = mapped_column(String(1000), unique=True, nullable=False)
    source_id: Mapped[str | None] = mapped_column(String(120), index=True)

    title: Mapped[str | None] = mapped_column(String(500))
    make: Mapped[str | None] = mapped_column(String(120), index=True)
    model: Mapped[str | None] = mapped_column(String(160), index=True)
    year: Mapped[int | None] = mapped_column(Integer, index=True)

    price: Mapped[float | None] = mapped_column(Numeric(14, 2), index=True)
    currency: Mapped[str | None] = mapped_column(String(8), default="AED")
    mileage_km: Mapped[int | None] = mapped_column(Integer)

    transmission: Mapped[str | None] = mapped_column(String(80))
    fuel_type: Mapped[str | None] = mapped_column(String(80))
    body_type: Mapped[str | None] = mapped_column(String(80))
    exterior_color: Mapped[str | None] = mapped_column(String(80))
    interior_color: Mapped[str | None] = mapped_column(String(80))

    engine_capacity: Mapped[str | None] = mapped_column(String(60))
    cylinders: Mapped[int | None] = mapped_column(Integer)
    horsepower: Mapped[int | None] = mapped_column(Integer)

    specifications: Mapped[dict | None] = mapped_column(JSON)
    location: Mapped[str | None] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)

    dealer_name: Mapped[str | None] = mapped_column(String(200))
    dealer_phone: Mapped[str | None] = mapped_column(String(80))
    dealer_info: Mapped[dict | None] = mapped_column(JSON)

    image_urls: Mapped[list | None] = mapped_column(JSON)
    raw_data: Mapped[dict | None] = mapped_column(JSON)

    listing_status: Mapped[str | None] = mapped_column(String(32), index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    first_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_cars_make_model_year", "make", "model", "year"),)

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"<Car id={self.id} url={self.listing_url!r}>"


class ScrapeRun(Base):
    """One counted scraping run. Rows are never deleted (rolling-window audit)."""

    __tablename__ = "scrape_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="running", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    sitemap_index_url: Mapped[str | None] = mapped_column(String(1000))
    sitemap_files: Mapped[list | None] = mapped_column(JSON)

    listings_discovered: Mapped[int] = mapped_column(Integer, default=0)
    listings_processed: Mapped[int] = mapped_column(Integer, default=0)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_seconds: Mapped[float | None] = mapped_column(Numeric(10, 2))

    error_message: Mapped[str | None] = mapped_column(Text)

    tasks: Mapped[list["ScrapeTask"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class ScrapeTask(Base):
    """Per-listing progress inside a run; makes scraping resumable."""

    __tablename__ = "scrape_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("scrape_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    listing_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    state: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    run: Mapped[ScrapeRun] = relationship(back_populates="tasks")

    __table_args__ = (
        UniqueConstraint("run_id", "listing_url", name="uq_scrape_tasks_run_url"),
        Index("ix_scrape_tasks_run_state", "run_id", "state"),
    )
