"""Batching and continuous-run behaviour of the scraper (no browser needed)."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app import scraper as scraper_module
from app.limiter import RunPlan
from app.models import Car, ScrapeRun
from app.repository import (
    create_tasks,
    mark_tasks_bulk,
    pending_tasks,
    tasks_by_ids,
    upsert_cars_bulk,
)
from app.scraper import RunStats, _acquire_run_plan, _process_listings, _seconds_until
from app.sitemap import AccessDenied

URL = "https://www.dubicars.com/car-{i}-1.html"


def _payload(url: str, **overrides) -> dict:
    data = {"listing_url": url, "title": f"Listing {url}", "price": 1000}
    data.update(overrides)
    return data


async def _no_sleep(_seconds: float) -> None:
    return None


def _count(db, model) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def _seed_run(session_factory, urls: list[str]) -> int:
    now = datetime.now(timezone.utc)
    with session_factory() as db:
        run = ScrapeRun(status="running", started_at=now, heartbeat_at=now)
        db.add(run)
        db.commit()
        run_id = run.id
        create_tasks(db, run_id, urls)
        db.commit()
    return run_id


# ---------------------------------------------------------------------------#
# Bulk persistence
# ---------------------------------------------------------------------------#
def test_bulk_upsert_inserts_a_whole_batch_at_once(db):
    items = [_payload(URL.format(i=i)) for i in range(10)]

    results = upsert_cars_bulk(db, items)
    db.commit()

    assert len(results) == 10
    assert all(result.created for result in results)
    assert _count(db, Car) == 10


def test_bulk_upsert_updates_in_place_without_duplicates_or_blank_values(db):
    urls = [URL.format(i=i) for i in range(10)]
    upsert_cars_bulk(db, [_payload(url) for url in urls])
    db.commit()

    results = upsert_cars_bulk(
        db,
        [_payload(url, price=2500) for url in urls]
        + [_payload(urls[0], title=None, price=None)],
    )
    db.commit()

    assert len(results) == 11
    assert all(not result.created for result in results)
    assert _count(db, Car) == 10
    prices = db.scalars(select(Car.price)).all()
    assert all(float(price) == 2500.0 for price in prices)
    assert all(car.title for car in db.scalars(select(Car)).all())


def test_mark_tasks_bulk_updates_every_task_of_the_batch(db):
    now = datetime.now(timezone.utc)
    run = ScrapeRun(status="running", started_at=now, heartbeat_at=now)
    db.add(run)
    db.commit()
    create_tasks(db, run.id, [URL.format(i=i) for i in range(10)])
    db.commit()

    tasks = list(tasks_by_ids(db, [task.id for task in pending_tasks(db, run.id)]).values())
    mark_tasks_bulk(db, tasks, "done")
    db.commit()

    assert pending_tasks(db, run.id) == []
    assert all(task.state == "done" and task.attempts == 1 for task in tasks)


# ---------------------------------------------------------------------------#
# The batch loop
# ---------------------------------------------------------------------------#
def test_loop_keeps_going_batch_after_batch(session_factory, monkeypatch):
    monkeypatch.setattr(scraper_module, "SessionLocal", session_factory)
    urls = [URL.format(i=i) for i in range(25)]
    run_id = _seed_run(session_factory, urls)
    fetched: list[str] = []
    stats = RunStats()

    async def fetch(url: str) -> str:
        fetched.append(url)
        return "<html></html>"

    outcome = asyncio.run(
        _process_listings(
            run_id=run_id,
            batch_size=10,
            max_listings=1000,
            fetch_next_batch=lambda size: scraper_module._next_batch(run_id, size),
            fetch_page=fetch,
            persist_batch=scraper_module._persist_batch,
            stats=stats,
            parse=lambda html, url: _payload(url),
            delay=0,
            sleep=_no_sleep,
        )
    )

    assert outcome.blocked_reason is None
    assert outcome.exit_code == 0
    assert len(fetched) == 25  # it did not stop after the first batch of 10
    assert stats.batches == 3
    assert (stats.processed, stats.new, stats.skipped, stats.failed) == (25, 25, 0, 0)
    with session_factory() as db:
        assert _count(db, Car) == 25
        assert pending_tasks(db, run_id) == []


def test_run_budget_stops_the_loop_cleanly(session_factory, monkeypatch):
    monkeypatch.setattr(scraper_module, "SessionLocal", session_factory)
    urls = [URL.format(i=i) for i in range(25)]
    run_id = _seed_run(session_factory, urls)
    stats = RunStats()

    async def fetch(url: str) -> str:
        return "<html></html>"

    outcome = asyncio.run(
        _process_listings(
            run_id=run_id,
            batch_size=10,
            max_listings=12,
            fetch_next_batch=lambda size: scraper_module._next_batch(run_id, size),
            fetch_page=fetch,
            persist_batch=scraper_module._persist_batch,
            stats=stats,
            parse=lambda html, url: _payload(url),
            delay=0,
            sleep=_no_sleep,
        )
    )

    assert outcome.exit_code == 0
    assert stats.processed == 12
    with session_factory() as db:
        assert _count(db, Car) == 12
        assert len(pending_tasks(db, run_id)) == 13


def test_access_block_saves_the_listings_read_before_it(session_factory, monkeypatch):
    monkeypatch.setattr(scraper_module, "SessionLocal", session_factory)
    urls = [URL.format(i=i) for i in range(5)]
    run_id = _seed_run(session_factory, urls)
    stats = RunStats()
    calls = {"count": 0}

    async def fetch(url: str) -> str:
        calls["count"] += 1
        if calls["count"] == 3:
            raise AccessDenied(f"HTTP 403 for {url}; access refused.")
        return "<html></html>"

    outcome = asyncio.run(
        _process_listings(
            run_id=run_id,
            batch_size=10,
            max_listings=1000,
            fetch_next_batch=lambda size: scraper_module._next_batch(run_id, size),
            fetch_page=fetch,
            persist_batch=scraper_module._persist_batch,
            stats=stats,
            parse=lambda html, url: _payload(url),
            delay=0,
            sleep=_no_sleep,
        )
    )

    assert outcome.blocked_reason is not None
    assert outcome.exit_code == 2
    assert stats.processed == 2  # the two listings read before the refusal are kept
    with session_factory() as db:
        assert _count(db, Car) == 2
        assert len(pending_tasks(db, run_id)) == 3


def test_failed_listing_does_not_stop_the_batch(session_factory, monkeypatch):
    monkeypatch.setattr(scraper_module, "SessionLocal", session_factory)
    urls = [URL.format(i=i) for i in range(10)]
    run_id = _seed_run(session_factory, urls)
    stats = RunStats()
    calls = {"count": 0}

    async def fetch(url: str) -> str:
        calls["count"] += 1
        if calls["count"] == 4:
            raise RuntimeError("page crashed")
        return "<html></html>"

    outcome = asyncio.run(
        _process_listings(
            run_id=run_id,
            batch_size=10,
            max_listings=1000,
            fetch_next_batch=lambda size: scraper_module._next_batch(run_id, size),
            fetch_page=fetch,
            persist_batch=scraper_module._persist_batch,
            stats=stats,
            parse=lambda html, url: _payload(url),
            delay=0,
            sleep=_no_sleep,
        )
    )

    assert outcome.exit_code == 0
    assert stats.failed == 1
    assert stats.processed == 9


# ---------------------------------------------------------------------------#
# Continuous mode
# ---------------------------------------------------------------------------#
def _args(**overrides) -> argparse.Namespace:
    base = {"once": False, "resume": None}
    base.update(overrides)
    return argparse.Namespace(**base)


def test_continuous_mode_waits_for_the_next_window(monkeypatch):
    refused = RunPlan(
        allowed=False,
        reason="limit_reached",
        runs_in_window=5,
        next_allowed_at=datetime.now(timezone.utc) + timedelta(seconds=20),
    )
    allowed = RunPlan(allowed=True, resumed=False, runs_in_window=1)
    answers = [refused, allowed]
    sleeps: list[float] = []

    def fake_plan_run(*_args, **_kwargs):
        return answers.pop(0)

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(scraper_module, "plan_run", fake_plan_run)
    monkeypatch.setattr(scraper_module.asyncio, "sleep", fake_sleep)

    plan = asyncio.run(_acquire_run_plan(_args(), resume=False))

    assert plan.allowed is True
    assert len(sleeps) == 1
    assert 5.0 <= sleeps[0] <= 40.0


def test_once_mode_reports_the_limit_instead_of_waiting(monkeypatch):
    refused = RunPlan(
        allowed=False,
        reason="limit_reached",
        runs_in_window=5,
        next_allowed_at=datetime.now(timezone.utc) + timedelta(minutes=20),
    )

    def fake_plan_run(*_args, **_kwargs):
        return refused

    async def fail_sleep(_seconds: float) -> None:  # pragma: no cover - must not run
        raise AssertionError("--once must not wait")

    monkeypatch.setattr(scraper_module, "plan_run", fake_plan_run)
    monkeypatch.setattr(scraper_module.asyncio, "sleep", fail_sleep)

    plan = asyncio.run(_acquire_run_plan(_args(once=True), resume=False))

    assert plan.allowed is False
    assert plan.reason == "limit_reached"


def test_seconds_until_is_never_below_five_seconds():
    assert _seconds_until(None) == 60.0
    assert _seconds_until(datetime.now(timezone.utc) - timedelta(minutes=5)) == 5.0
    wait = _seconds_until(datetime.now(timezone.utc) + timedelta(seconds=30))
    assert 25.0 <= wait <= 40.0
