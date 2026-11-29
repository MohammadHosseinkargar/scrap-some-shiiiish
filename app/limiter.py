"""Persistent global run limiter.

The authorized limit is **5 complete scraping runs in any rolling 60 minutes**.
It is enforced from the ``scrape_runs`` table, not memory, so restarts and
separate processes share the same budget. A PostgreSQL transaction-scoped
advisory lock makes the check-and-insert atomic.

A run is counted when it actually starts scraping (a row is inserted at that
moment). Resuming an interrupted run keeps the original ``started_at``, so it
never consumes an extra slot while it is still inside the window.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import RATE_LIMIT_WINDOW_MINUTES, settings
from app.models import ScrapeRun
from app.repository import count_tasks, utcnow

log = logging.getLogger("dubicars.limiter")

ADVISORY_LOCK_KEY = 0x64756269  # "dubi"
_RESUMABLE_STATES = ("running", "interrupted")


@dataclass
class RunPlan:
    allowed: bool
    reason: str | None = None
    run: ScrapeRun | None = None
    resumed: bool = False
    runs_in_window: int = 0
    next_allowed_at: datetime | None = None
    active_run_id: int | None = None


def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _acquire_lock(db: Session) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": ADVISORY_LOCK_KEY})


def recent_runs(db: Session, limit: int = 200) -> list[ScrapeRun]:
    stmt = select(ScrapeRun).order_by(ScrapeRun.started_at.desc(), ScrapeRun.id.desc()).limit(limit)
    return list(db.scalars(stmt).all())


def plan_run(
    session_factory: sessionmaker,
    *,
    max_runs: int | None = None,
    window_minutes: int | None = None,
    resume: bool | None = None,
    stale_minutes: int | None = None,
    now: datetime | None = None,
    sitemap_index_url: str | None = None,
) -> RunPlan:
    """Decide whether a run may start, resume an interrupted one, or refuse."""
    max_runs = max_runs if max_runs is not None else settings.max_runs_per_hour
    window_minutes = window_minutes if window_minutes is not None else RATE_LIMIT_WINDOW_MINUTES
    resume = settings.resume_enabled if resume is None else resume
    stale_minutes = stale_minutes if stale_minutes is not None else settings.stale_run_minutes
    now = now or utcnow()
    window_start = now - timedelta(minutes=window_minutes)

    with session_factory() as db:
        _acquire_lock(db)

        runs = [run for run in recent_runs(db) if _as_utc(run.started_at) > window_start]
        runs_in_window = len(runs)

        # Another live process must not run concurrently.
        for run in runs:
            if run.status != "running":
                continue
            heartbeat = _as_utc(run.heartbeat_at or run.started_at)
            if heartbeat >= now - timedelta(minutes=stale_minutes):
                log.warning(
                    "run #%s is still active (heartbeat %s); refusing to start another",
                    run.id,
                    heartbeat.isoformat(),
                )
                db.commit()
                return RunPlan(
                    allowed=False,
                    reason="run_in_progress",
                    runs_in_window=runs_in_window,
                    active_run_id=run.id,
                )

        # Resume an interrupted run instead of spending a new slot.
        if resume:
            for run in runs:
                if run.status not in _RESUMABLE_STATES:
                    continue
                pending = count_tasks(db, run.id, "pending")
                if pending:
                    log.info(
                        "resuming run #%s with %d pending listing(s)", run.id, pending
                    )
                    db.commit()
                    return RunPlan(
                        allowed=True,
                        reason="resumed",
                        run=run,
                        resumed=True,
                        runs_in_window=runs_in_window,
                    )
                # Nothing left to do: close it out so it stops blocking resumes.
                run.status = "abandoned"
                log.info("run #%s has no pending tasks; marked as abandoned", run.id)

        if runs_in_window >= max_runs:
            earliest = min(_as_utc(run.started_at) for run in runs)
            next_allowed = earliest + timedelta(minutes=window_minutes)
            db.commit()
            log.warning(
                "run limit reached: %d/%d run(s) in the last %d minutes",
                runs_in_window,
                max_runs,
                window_minutes,
            )
            return RunPlan(
                allowed=False,
                reason="limit_reached",
                runs_in_window=runs_in_window,
                next_allowed_at=next_allowed,
            )

        run = ScrapeRun(
            status="running",
            started_at=now,
            heartbeat_at=now,
            sitemap_index_url=sitemap_index_url or settings.sitemap_index_url,
        )
        db.add(run)
        db.commit()
        log.info(
            "run #%s started (%d/%d run(s) used in the last %d minutes)",
            run.id,
            runs_in_window + 1,
            max_runs,
            window_minutes,
        )
        return RunPlan(
            allowed=True,
            run=run,
            resumed=False,
            runs_in_window=runs_in_window + 1,
        )


def touch_run(db: Session, run: ScrapeRun, now: datetime | None = None) -> None:
    run.heartbeat_at = now or utcnow()
    db.flush()


def finish_run(
    db: Session,
    run: ScrapeRun,
    status: str,
    *,
    error: str | None = None,
    duration_seconds: float | None = None,
    listings_discovered: int | None = None,
    listings_processed: int | None = None,
    new_count: int | None = None,
    updated_count: int | None = None,
    skipped_count: int | None = None,
    failed_count: int | None = None,
    sitemap_files: list[str] | None = None,
) -> None:
    now = utcnow()
    run.status = status
    run.finished_at = now
    run.heartbeat_at = now
    if error:
        run.error_message = error[:2000]
    if duration_seconds is not None:
        run.duration_seconds = round(duration_seconds, 2)
    for field_name, value in (
        ("listings_discovered", listings_discovered),
        ("listings_processed", listings_processed),
        ("new_count", new_count),
        ("updated_count", updated_count),
        ("skipped_count", skipped_count),
        ("failed_count", failed_count),
    ):
        if value is not None:
            setattr(run, field_name, value)
    if sitemap_files is not None:
        run.sitemap_files = sitemap_files
    db.commit()
    log.info("run #%s finished with status=%s", run.id, status)


def runs_summary(
    session_factory: sessionmaker,
    window_minutes: int = RATE_LIMIT_WINDOW_MINUTES,
    now: datetime | None = None,
) -> dict:
    """Helper for the CLI/API status output."""
    now = now or utcnow()
    window_start = now - timedelta(minutes=window_minutes)
    with session_factory() as db:
        runs = [run for run in recent_runs(db) if _as_utc(run.started_at) > window_start]
        return {
            "runs_in_window": len(runs),
            "window_minutes": window_minutes,
            "starts": [_as_utc(run.started_at).isoformat() for run in runs],
            "next_allowed_at": (
                (min(_as_utc(run.started_at) for run in runs) + timedelta(minutes=window_minutes)).isoformat()
                if runs
                else None
            ),
        }
