from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import Car, ScrapeRun
from app.repository import (
    create_tasks,
    mark_task,
    pending_tasks,
    prioritize_listing_urls,
    upsert_car,
)

URL = "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html"
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def sample(**overrides) -> dict:
    data = {
        "listing_url": URL,
        "source_id": "61888",
        "title": "2004 Ferrari 456 M GTA",
        "make": "Ferrari",
        "model": "456 M GTA",
        "year": 2004,
        "price": 185000.0,
        "currency": "AED",
        "mileage_km": 62000,
        "transmission": "Automatic",
        "fuel_type": "Petrol",
        "body_type": "Coupe",
        "exterior_color": "Red",
        "interior_color": "Tan Leather",
        "engine_capacity": "5.5L",
        "cylinders": 12,
        "horsepower": 436,
        "specifications": {"regional_specs": "GCC Specs"},
        "description": "Full service history",
        "location": "Dubai",
        "dealer_name": "Dubai Prestige Motors",
        "dealer_phone": "+971 4 123 4567",
        "dealer_info": {"name": "Dubai Prestige Motors"},
        "image_urls": ["https://cdn.dubicars.com/1.jpg", "https://cdn.dubicars.com/2.jpg"],
        "published_at": datetime(2026, 11, 20, 9, 15, tzinfo=timezone.utc),
        "listing_status": "available",
        "raw_data": {"jsonld": [{"@type": "Car"}], "specs": {"make": "Ferrari"}},
    }
    data.update(overrides)
    return data


def test_insert_and_duplicate_prevention(session_factory):
    with session_factory() as db:
        first = upsert_car(db, sample(), now=NOW)
        db.commit()
        assert first.created is True

    with session_factory() as db:
        second = upsert_car(db, sample(), now=NOW + timedelta(hours=1))
        db.commit()
        assert second.created is False
        assert second.changed == []
        assert db.scalar(select(func.count()).select_from(Car)) == 1


def test_changed_values_are_updated(session_factory):
    with session_factory() as db:
        upsert_car(db, sample(), now=NOW)
        db.commit()

    with session_factory() as db:
        result = upsert_car(
            db,
            sample(price=179000.0, mileage_km=63000, listing_status="sold"),
            now=NOW + timedelta(hours=1),
        )
        db.commit()
        assert result.created is False
        assert set(result.changed) >= {"price", "mileage_km", "listing_status"}
        car = db.scalar(select(Car).where(Car.listing_url == URL))
        assert float(car.price) == 179000.0
        assert car.mileage_km == 63000
        assert car.listing_status == "sold"


@pytest.mark.parametrize(
    "override",
    [
        {"title": None},
        {"title": "   "},
        {"price": None},
        {"make": None, "model": None},
        {"image_urls": []},
        {"specifications": {}},
        {"description": ""},
    ],
)
def test_missing_values_never_overwrite_existing(session_factory, override):
    with session_factory() as db:
        upsert_car(db, sample(), now=NOW)
        db.commit()

    with session_factory() as db:
        upsert_car(db, sample(**override), now=NOW + timedelta(hours=1))
        db.commit()
        car = db.scalar(select(Car).where(Car.listing_url == URL))
        assert car.title == "2004 Ferrari 456 M GTA"
        assert float(car.price) == 185000.0
        assert car.make == "Ferrari"
        assert car.model == "456 M GTA"
        assert car.image_urls == [
            "https://cdn.dubicars.com/1.jpg",
            "https://cdn.dubicars.com/2.jpg",
        ]
        assert car.specifications == {"regional_specs": "GCC Specs"}
        assert car.description == "Full service history"


def test_image_lists_are_merged_and_preserved(session_factory):
    with session_factory() as db:
        upsert_car(db, sample(), now=NOW)
        db.commit()

    with session_factory() as db:
        upsert_car(
            db,
            sample(image_urls=["https://cdn.dubicars.com/3.jpg", "https://cdn.dubicars.com/2.jpg"]),
            now=NOW + timedelta(hours=1),
        )
        db.commit()
        car = db.scalar(select(Car).where(Car.listing_url == URL))
        assert car.image_urls == [
            "https://cdn.dubicars.com/1.jpg",
            "https://cdn.dubicars.com/2.jpg",
            "https://cdn.dubicars.com/3.jpg",
        ]


def test_first_seen_and_last_checked_timestamps(session_factory):
    later = NOW + timedelta(hours=3)
    with session_factory() as db:
        upsert_car(db, sample(), now=NOW)
        db.commit()
    with session_factory() as db:
        upsert_car(db, sample(), now=later)
        db.commit()

    with session_factory() as db:
        car = db.scalar(select(Car).where(Car.listing_url == URL))
        assert car.first_seen_at is not None
        assert car.last_checked_at is not None
        assert car.last_seen_at is not None
        assert car.first_seen_at.replace(tzinfo=None) == NOW.replace(tzinfo=None)
        assert car.last_checked_at.replace(tzinfo=None) == later.replace(tzinfo=None)
        assert car.last_seen_at.replace(tzinfo=None) == later.replace(tzinfo=None)


def test_raw_data_is_merged_not_replaced(session_factory):
    with session_factory() as db:
        upsert_car(db, sample(), now=NOW)
        db.commit()

    with session_factory() as db:
        upsert_car(db, sample(raw_data={"og": {"og:title": "x"}}), now=NOW)
        db.commit()
        car = db.scalar(select(Car).where(Car.listing_url == URL))
        assert car.raw_data["jsonld"] == [{"@type": "Car"}]
        assert car.raw_data["og"] == {"og:title": "x"}


def test_prioritize_unseen_then_oldest_checked(session_factory):
    old = "https://www.dubicars.com/2010-old-car-111.html"
    recent = "https://www.dubicars.com/2011-recent-car-222.html"
    new = "https://www.dubicars.com/2012-new-car-333.html"

    with session_factory() as db:
        upsert_car(db, sample(listing_url=old, image_urls=[]), now=NOW)
        upsert_car(db, sample(listing_url=recent, image_urls=[]), now=NOW)
        car = db.scalar(select(Car).where(Car.listing_url == recent))
        car.last_checked_at = NOW
        car_old = db.scalar(select(Car).where(Car.listing_url == old))
        car_old.last_checked_at = NOW - timedelta(days=10)
        db.commit()

        ordered = prioritize_listing_urls(db, [recent, new, old], limit=2)
        assert ordered == [new, old]


def test_task_queue_is_idempotent(session_factory):
    with session_factory() as db:
        run = ScrapeRun(status="running", started_at=NOW, heartbeat_at=NOW)
        db.add(run)
        db.commit()

        assert create_tasks(db, run.id, ["https://a", "https://b", "https://a"]) == 2
        db.commit()
        assert create_tasks(db, run.id, ["https://b", "https://c"]) == 1
        db.commit()

        tasks = pending_tasks(db, run.id)
        assert [task.listing_url for task in tasks] == ["https://a", "https://b", "https://c"]
        assert pending_tasks(db, run.id, limit=2) == tasks[:2]


def test_mark_task_records_progress_and_errors(session_factory):
    with session_factory() as db:
        run = ScrapeRun(status="running", started_at=NOW, heartbeat_at=NOW)
        db.add(run)
        db.commit()
        create_tasks(db, run.id, ["https://a", "https://b"])
        db.commit()
        tasks = pending_tasks(db, run.id)
        mark_task(db, tasks[0], "done")
        mark_task(db, tasks[1], "failed", error="timeout")
        db.commit()

    with session_factory() as db:
        assert [task.state for task in pending_tasks(db, run.id)] == []
        done = db.scalar(select(func.count()).select_from(Car))  # unrelated, sanity only
        assert done == 0
