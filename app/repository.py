"""Persistence helpers: merge-safe upsert, progress queue, run bookkeeping."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Car, ScrapeTask

log = logging.getLogger("dubicars.repository")

# Fields where new values are merged instead of replacing old ones.
MERGE_LIST_FIELDS = {"image_urls"}
MERGE_DICT_FIELDS = {"raw_data", "specifications"}
# Never touched on update.
IMMUTABLE_FIELDS = {"id", "first_seen_at"}


@dataclass
class UpsertResult:
    car: Car
    created: bool
    changed: list[str] = field(default_factory=list)

    @property
    def changed_any(self) -> bool:
        return bool(self.changed)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def is_blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _same(old, new) -> bool:
    if old is None:
        return new is None
    if isinstance(old, Decimal) or isinstance(new, Decimal):
        try:
            return Decimal(str(old)) == Decimal(str(new))
        except (InvalidOperation, ValueError):
            return str(old) == str(new)
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        return float(old) == float(new)
    if isinstance(old, datetime) and isinstance(new, datetime):
        old_aware = old if old.tzinfo else old.replace(tzinfo=timezone.utc)
        new_aware = new if new.tzinfo else new.replace(tzinfo=timezone.utc)
        return old_aware == new_aware
    return old == new


def merge_lists(old, new) -> list:
    merged: list = []
    seen: set = set()
    for item in list(old or []) + list(new or []):
        if not isinstance(item, str) or not item.strip():
            continue
        if item in seen:
            continue
        seen.add(item)
        merged.append(item)
    return merged


def _payload_for(data: dict) -> dict:
    return {key: value for key, value in data.items() if hasattr(Car, key)}


def _new_car(payload: dict, now: datetime) -> Car:
    car = Car(**payload)
    car.source = car.source or "dubicars"
    car.first_seen_at = now
    car.last_seen_at = now
    car.last_checked_at = now
    return car


def _merge_payload(car: Car, payload: dict, now: datetime) -> list[str]:
    """Apply a parsed payload to an existing row without losing information."""
    changed: list[str] = []
    for key, new_value in payload.items():
        if key in IMMUTABLE_FIELDS or is_blank(new_value):
            continue
        old_value = getattr(car, key)

        if key in MERGE_LIST_FIELDS:
            merged = merge_lists(old_value, new_value)
            if merged != list(old_value or []):
                setattr(car, key, merged)
                changed.append(key)
        elif key in MERGE_DICT_FIELDS:
            merged = dict(old_value or {})
            merged.update(new_value)
            if merged != (old_value or {}):
                setattr(car, key, merged)
                changed.append(key)
        elif not _same(old_value, new_value):
            setattr(car, key, new_value)
            changed.append(key)

    car.last_seen_at = now
    car.last_checked_at = now
    return changed


def upsert_car(db: Session, data: dict, now: datetime | None = None) -> UpsertResult:
    """Insert or update one listing without losing existing information.

    * existing non-empty values are never replaced by ``None``/empty values;
    * image URL lists are unioned so a partial page keeps the old gallery;
    * ``first_seen_at`` is set once, ``last_seen_at``/``last_checked_at`` on
      every successful check.
    """
    now = now or utcnow()
    payload = _payload_for(data)

    car = db.scalar(select(Car).where(Car.listing_url == payload["listing_url"]))
    if car is None:
        car = _new_car(payload, now)
        db.add(car)
        db.flush()
        return UpsertResult(
            car=car,
            created=True,
            changed=[key for key, value in payload.items() if not is_blank(value)],
        )

    changed = _merge_payload(car, payload, now)
    db.flush()
    return UpsertResult(car=car, created=False, changed=changed)


def upsert_cars_bulk(
    db: Session, items: list[dict], now: datetime | None = None
) -> list[UpsertResult]:
    """Insert or update a whole batch with one lookup query and one flush.

    Duplicate URLs inside the same batch are merged into a single row, and rows
    already in the database are updated in place, so a listing is never stored
    twice. The merge rules are identical to :func:`upsert_car`.
    """
    now = now or utcnow()
    payloads = [
        payload
        for payload in (_payload_for(item) for item in items)
        if (payload.get("listing_url") or "").strip()
    ]
    if not payloads:
        return []

    urls = [payload["listing_url"] for payload in payloads]
    existing: dict[str, Car] = {}
    for start in range(0, len(urls), 500):
        chunk = urls[start : start + 500]
        for car in db.scalars(select(Car).where(Car.listing_url.in_(chunk))).all():
            existing[car.listing_url] = car

    results: list[UpsertResult] = []
    for payload in payloads:
        car = existing.get(payload["listing_url"])
        if car is None:
            car = _new_car(payload, now)
            db.add(car)
            existing[car.listing_url] = car  # guard duplicates inside this batch
            results.append(
                UpsertResult(
                    car=car,
                    created=True,
                    changed=[key for key, value in payload.items() if not is_blank(value)],
                )
            )
        else:
            results.append(
                UpsertResult(car=car, created=False, changed=_merge_payload(car, payload, now))
            )

    db.flush()
    return results


# ---------------------------------------------------------------------------
# Work queue
# ---------------------------------------------------------------------------
def create_tasks(db: Session, run_id: int, urls: list[str], now: datetime | None = None) -> int:
    now = now or utcnow()
    existing = set(
        db.scalars(select(ScrapeTask.listing_url).where(ScrapeTask.run_id == run_id)).all()
    )
    added = 0
    for url in urls:
        if not url or url in existing:
            continue
        db.add(
            ScrapeTask(
                run_id=run_id,
                listing_url=url,
                state="pending",
                attempts=0,
                updated_at=now,
            )
        )
        existing.add(url)
        added += 1
    if added:
        db.flush()
    return added


def pending_tasks(db: Session, run_id: int, limit: int | None = None) -> list[ScrapeTask]:
    stmt = (
        select(ScrapeTask)
        .where(ScrapeTask.run_id == run_id, ScrapeTask.state == "pending")
        .order_by(ScrapeTask.id)
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return list(db.scalars(stmt).all())


def count_tasks(db: Session, run_id: int, state: str | None = None) -> int:
    stmt = select(func.count()).select_from(ScrapeTask).where(ScrapeTask.run_id == run_id)
    if state:
        stmt = stmt.where(ScrapeTask.state == state)
    return int(db.scalar(stmt) or 0)


def prioritize_listing_urls(db: Session, urls: list[str], limit: int | None = None) -> list[str]:
    """Order discovered URLs so every run adds value.

    Never-seen listings come first (newest sitemap order is preserved), then
    known listings ordered by how long ago they were checked.
    """
    unique = list(dict.fromkeys(url for url in urls if url))
    if not unique:
        return []

    known: dict[str, datetime | None] = {}
    for start in range(0, len(unique), 500):
        chunk = unique[start : start + 500]
        rows = db.execute(
            select(Car.listing_url, Car.last_checked_at).where(Car.listing_url.in_(chunk))
        ).all()
        for url, checked in rows:
            known[url] = checked

    unseen = [url for url in unique if url not in known]
    seen = [url for url in unique if url in known]
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    seen.sort(
        key=lambda url: (
            known[url].replace(tzinfo=timezone.utc)
            if known[url] is not None and known[url].tzinfo is None
            else (known[url] or oldest)
        )
    )
    ordered = unseen + seen
    return ordered[:limit] if limit else ordered


def mark_task(
    db: Session,
    task: ScrapeTask,
    state: str,
    error: str | None = None,
    now: datetime | None = None,
) -> None:
    now = now or utcnow()
    task.state = state
    task.attempts = (task.attempts or 0) + 1
    task.last_error = (error or None)
    task.updated_at = now
    db.flush()


def mark_tasks_bulk(
    db: Session,
    tasks: list[ScrapeTask],
    state: str,
    error: str | None = None,
    now: datetime | None = None,
) -> None:
    """Update the state of every task of a batch with a single flush."""
    now = now or utcnow()
    for task in tasks:
        task.state = state
        task.attempts = (task.attempts or 0) + 1
        task.last_error = (error or None)
        task.updated_at = now
    if tasks:
        db.flush()


def tasks_by_ids(db: Session, task_ids: list[int]) -> dict[int, ScrapeTask]:
    """Load a batch of queue rows in one query, keyed by id."""
    if not task_ids:
        return {}
    rows = db.scalars(select(ScrapeTask).where(ScrapeTask.id.in_(task_ids))).all()
    return {task.id: task for task in rows}
