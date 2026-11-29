from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import sessionmaker

from app.config import AUTHORIZED_MAX_RUNS_PER_HOUR, Settings
from app.limiter import finish_run, plan_run, runs_summary
from app.models import ScrapeRun
from app.repository import create_tasks

START = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _complete(session_factory, plan) -> None:
    with session_factory() as db:
        finish_run(db, db.get(ScrapeRun, plan.run.id), "completed")


def _start_run(session_factory, at: datetime, status: str = "completed") -> int:
    with session_factory() as db:
        run = ScrapeRun(status=status, started_at=at, heartbeat_at=at)
        db.add(run)
        db.commit()
        return run.id


def test_five_runs_then_limit_reached(session_factory):
    for minute in range(5):
        plan = plan_run(
            session_factory,
            max_runs=5,
            window_minutes=60,
            resume=False,
            now=START + timedelta(minutes=minute),
        )
        assert plan.allowed is True
        assert plan.resumed is False
        assert plan.runs_in_window == minute + 1
        _complete(session_factory, plan)

    denied = plan_run(
        session_factory, max_runs=5, window_minutes=60, resume=False, now=START + timedelta(minutes=10)
    )

    assert denied.allowed is False
    assert denied.reason == "limit_reached"
    assert denied.runs_in_window == 5
    assert denied.run is None
    assert denied.next_allowed_at == START + timedelta(minutes=60)


def test_window_rolls_forward(session_factory):
    for minute in range(5):
        _start_run(session_factory, START + timedelta(minutes=minute))

    inside = plan_run(session_factory, max_runs=5, resume=False, now=START + timedelta(minutes=59))
    assert inside.allowed is False

    # Exactly 60 minutes after the first start it falls out of the rolling window.
    after = plan_run(session_factory, max_runs=5, resume=False, now=START + timedelta(minutes=61))
    assert after.allowed is True
    assert after.runs_in_window == 4  # three runs inside the window + this new one


def test_limiter_survives_a_new_process(session_factory, engine):
    for minute in range(5):
        _start_run(session_factory, START + timedelta(minutes=minute))

    restarted_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    denied = plan_run(restarted_factory, max_runs=5, resume=False, now=START + timedelta(minutes=30))

    assert denied.allowed is False
    assert denied.reason == "limit_reached"


def test_active_run_blocks_concurrent_process(session_factory):
    _start_run(session_factory, START, status="running")

    plan = plan_run(
        session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=1)
    )

    assert plan.allowed is False
    assert plan.reason == "run_in_progress"
    assert plan.active_run_id is not None


def test_stale_running_run_is_resumed(session_factory):
    run_id = _start_run(session_factory, START, status="running")
    with session_factory() as db:
        run = db.get(ScrapeRun, run_id)
        run.heartbeat_at = START - timedelta(minutes=45)
        create_tasks(db, run_id, ["https://www.dubicars.com/a-car-1.html"])
        db.commit()

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=2))

    assert plan.allowed is True
    assert plan.resumed is True
    assert plan.run.id == run_id


def test_resume_does_not_consume_an_extra_slot(session_factory):
    interrupted = _start_run(session_factory, START + timedelta(minutes=4), status="interrupted")
    with session_factory() as db:
        create_tasks(db, interrupted, ["https://www.dubicars.com/a-car-2.html"])
        db.commit()
    for minute in range(4):
        _start_run(session_factory, START + timedelta(minutes=minute))

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=5))

    assert plan.allowed is True
    assert plan.resumed is True
    assert plan.run.id == interrupted
    assert plan.runs_in_window == 5


def test_run_without_pending_tasks_is_abandoned(session_factory):
    stale_id = _start_run(session_factory, START, status="interrupted")

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=3))

    assert plan.allowed is True
    assert plan.resumed is False
    assert plan.run.id != stale_id
    with session_factory() as db:
        assert db.get(ScrapeRun, stale_id).status == "abandoned"


def test_old_interrupted_run_outside_window_is_not_resumed(session_factory):
    old_id = _start_run(session_factory, START, status="interrupted")
    with session_factory() as db:
        create_tasks(db, old_id, ["https://www.dubicars.com/a-car-3.html"])
        db.commit()

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(hours=2))

    assert plan.allowed is True
    assert plan.resumed is False
    assert plan.run.id != old_id


def test_resume_disabled_starts_new_run(session_factory):
    run_id = _start_run(session_factory, START, status="interrupted")
    with session_factory() as db:
        create_tasks(db, run_id, ["https://www.dubicars.com/a-car-4.html"])
        db.commit()

    plan = plan_run(session_factory, max_runs=5, resume=False, now=START + timedelta(minutes=1))

    assert plan.allowed is True
    assert plan.resumed is False
    assert plan.run.id != run_id


def test_run_cap_cannot_be_raised_above_authorization():
    config = Settings(max_runs_per_hour=1000)

    assert AUTHORIZED_MAX_RUNS_PER_HOUR == 5
    assert config.max_runs_per_hour == 5


def test_listing_volume_is_raised_through_the_per_run_limit():
    config = Settings(
        max_runs_per_hour=5,
        max_listings_per_run=1000,
        request_delay_seconds=3.6,
        concurrency=1,
    )

    assert config.max_runs_per_hour == 5
    assert config.max_listings_per_run == 1000
    assert config.listing_throughput_per_hour >= 1000

    slower = Settings(
        max_runs_per_hour=5,
        max_listings_per_run=1000,
        request_delay_seconds=4.0,
        concurrency=1,
    )
    assert 800 <= slower.listing_throughput_per_hour <= 1000


def test_finish_run_stores_counts(session_factory):
    plan = plan_run(session_factory, max_runs=5, resume=False, now=START)
    with session_factory() as db:
        run = db.get(ScrapeRun, plan.run.id)
        finish_run(
            db,
            run,
            "completed",
            duration_seconds=12.345,
            listings_discovered=10,
            listings_processed=8,
            new_count=5,
            updated_count=2,
            skipped_count=1,
            failed_count=1,
        )

    with session_factory() as db:
        run = db.get(ScrapeRun, plan.run.id)
        assert run.status == "completed"
        assert run.listings_discovered == 10
        assert run.new_count == 5
        assert run.updated_count == 2
        assert run.skipped_count == 1
        assert run.failed_count == 1
        assert float(run.duration_seconds) == 12.35
        assert run.finished_at is not None

    summary = runs_summary(session_factory, window_minutes=60, now=START + timedelta(minutes=5))
    assert summary["runs_in_window"] == 1
    assert summary["next_allowed_at"] is not None
