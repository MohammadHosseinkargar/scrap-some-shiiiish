from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.limiter import finish_run, plan_run
from app.models import ScrapeRun, ScrapeTask
from app.repository import count_tasks, create_tasks, mark_task, pending_tasks

START = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
URLS = [
    "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html",
    "https://www.dubicars.com/2007-mercedes-benz-s600-large-126799.html",
    "https://www.dubicars.com/2012-land-rover-range-rover-sport-194295.html",
]


def _interrupted_run(session_factory, urls=URLS) -> int:
    with session_factory() as db:
        run = ScrapeRun(
            status="interrupted",
            started_at=START,
            heartbeat_at=START,
        )
        db.add(run)
        db.commit()
        create_tasks(db, run.id, urls)
        db.commit()
        return run.id


def test_progress_is_saved_after_each_listing(session_factory):
    run_id = _interrupted_run(session_factory)

    with session_factory() as db:
        tasks = pending_tasks(db, run_id)
        mark_task(db, tasks[0], "done")
        db.commit()

    # A new session sees the saved progress (simulating an application restart).
    with session_factory() as db:
        assert count_tasks(db, run_id, "done") == 1
        assert count_tasks(db, run_id, "pending") == 2
        assert [task.listing_url for task in pending_tasks(db, run_id)] == URLS[1:]


def test_resume_continues_only_pending_listings(session_factory):
    run_id = _interrupted_run(session_factory)
    with session_factory() as db:
        tasks = pending_tasks(db, run_id)
        mark_task(db, tasks[0], "done")
        db.commit()

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=5))

    assert plan.allowed is True
    assert plan.resumed is True
    assert plan.run.id == run_id
    with session_factory() as db:
        remaining = [task.listing_url for task in pending_tasks(db, run_id, limit=10)]
    assert remaining == URLS[1:]
    assert URLS[0] not in remaining


def test_failed_listing_does_not_block_the_rest(session_factory):
    run_id = _interrupted_run(session_factory)

    with session_factory() as db:
        tasks = pending_tasks(db, run_id)
        mark_task(db, tasks[0], "failed", error="navigation timeout")
        mark_task(db, tasks[1], "done")
        db.commit()

    with session_factory() as db:
        assert count_tasks(db, run_id, "failed") == 1
        assert count_tasks(db, run_id, "done") == 1
        remaining = pending_tasks(db, run_id)
        assert [task.listing_url for task in remaining] == [URLS[2]]
        failed = db.query(ScrapeTask).filter_by(state="failed").one()
        assert "timeout" in failed.last_error


def test_duplicate_urls_are_queued_once_per_run(session_factory):
    run_id = _interrupted_run(session_factory, urls=[URLS[0], URLS[0], URLS[1]])

    with session_factory() as db:
        assert count_tasks(db, run_id) == 2
        assert create_tasks(db, run_id, [URLS[0], URLS[2]]) == 1
        db.commit()
        assert count_tasks(db, run_id) == 3


def test_completed_run_is_not_resumed(session_factory):
    run_id = _interrupted_run(session_factory)
    with session_factory() as db:
        for task in pending_tasks(db, run_id):
            mark_task(db, task, "done")
        db.commit()
        finish_run(db, db.get(ScrapeRun, run_id), "completed")

    plan = plan_run(session_factory, max_runs=5, resume=True, now=START + timedelta(minutes=5))

    assert plan.allowed is True
    assert plan.resumed is False
    assert plan.run.id != run_id
