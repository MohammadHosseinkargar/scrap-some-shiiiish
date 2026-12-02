"""DubiCars used-car scraper CLI.

Flow: check database -> acquire a limiter slot -> discover listing URLs from the
sitemap index (or resume an interrupted run) -> read the queue in batches of
``BATCH_SIZE`` listings -> parse -> merge each batch into PostgreSQL in one
transaction -> immediately continue with the next batch, until the queue is empty
or the run budget is used.

The process then starts the next authorized run on its own, and when the hourly
run limit is reached it waits for the next permitted window instead of exiting.

The scraper never attempts to bypass Cloudflare, authentication or CAPTCHAs.
If the source refuses access it stops and reports it.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeout,
    async_playwright,
)
from sqlalchemy.exc import SQLAlchemyError

from app.config import AUTHORIZED_MAX_RUNS_PER_HOUR, PROJECT_ROOT, settings
from app.database import DatabaseUnavailable, SessionLocal, check_database, init_db
from app.limiter import RunPlan, finish_run, plan_run, runs_summary, touch_run
from app.logging_setup import setup_logging
from app.models import ScrapeRun, ScrapeTask
from app.parse import parse_listing
from app.repository import (
    UpsertResult,
    count_tasks,
    create_tasks,
    mark_task,
    mark_tasks_bulk,
    pending_tasks,
    prioritize_listing_urls,
    tasks_by_ids,
    upsert_cars_bulk,
)
from app.sitemap import AccessDenied, SitemapError, discover_listing_urls

log = logging.getLogger("dubicars.scraper")

BLOCK_STATUSES = {401, 403, 429, 503}
CHALLENGE_MARKERS = (
    "just a moment",
    "checking your browser",
    "cf-chl",
    "attention required",
    "verify you are human",
    "enable javascript and cookies to continue",
)

_logging_configured = False


@dataclass
class RunStats:
    discovered: int = 0
    processed: int = 0
    new: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    batches: int = 0
    failed_urls: list[str] = field(default_factory=list)

    def as_counts(self) -> dict:
        return {
            "listings_discovered": self.discovered,
            "listings_processed": self.processed,
            "new_count": self.new,
            "updated_count": self.updated,
            "skipped_count": self.skipped,
            "failed_count": self.failed,
        }

    def absorb(self, other: "RunStats") -> None:
        self.discovered += other.discovered
        self.processed += other.processed
        self.new += other.new
        self.updated += other.updated
        self.skipped += other.skipped
        self.failed += other.failed
        self.batches += other.batches
        self.failed_urls.extend(other.failed_urls)

    def summary(self) -> str:
        return (
            f"processed={self.processed} new={self.new} updated={self.updated} "
            f"skipped={self.skipped} failed={self.failed} batches={self.batches}"
        )


@dataclass
class BatchOutcome:
    """How the batch loop ended."""

    blocked_reason: str | None = None
    error_reason: str | None = None
    exit_code: int = 0


def _local_time(value: datetime | None) -> str:
    if value is None:
        return "unknown"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return f"{value.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')} ({value.isoformat()})"


def _seconds_until(target: datetime | None) -> float:
    """Wait time until ``target`` (at least 5 s, so a refused window is not retried early)."""
    if target is None:
        return 60.0
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return max(5.0, (target - datetime.now(timezone.utc)).total_seconds() + 2.0)


def _effective_limit(args: argparse.Namespace) -> int:
    return max(1, args.limit or settings.max_listings_per_run)


def _effective_batch_size(args: argparse.Namespace) -> int:
    return max(1, args.batch_size or settings.batch_size)


def _is_interstitial(title: str, html: str) -> bool:
    """True when the document itself is a bot-check page, not a plain refusal."""
    haystack = f"{title}\n{html[:8000]}".lower()
    return any(marker in haystack for marker in CHALLENGE_MARKERS)


def _looks_blocked(status: int | None, title: str, html: str) -> bool:
    if status in BLOCK_STATUSES:
        return True
    return _is_interstitial(title, html)


def _dump_blocked_page(url: str, status: int | None, title: str, html: str) -> None:
    """Keep what the source actually returned, so the refusal can be inspected."""
    if not settings.block_dump_html:
        return
    try:
        directory = Path(settings.block_dump_dir)
        if not directory.is_absolute():
            directory = PROJECT_ROOT / directory
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = directory / f"blocked-{stamp}.html"
        path.write_text(
            "<!-- url: {url}\n     status: {status}\n     title: {title} -->\n{html}".format(
                url=url, status=status, title=title, html=html
            ),
            encoding="utf-8",
        )
        log.warning("refused page saved for diagnosis: %s", path)
    except OSError as exc:  # diagnostics must never break the run
        log.debug("cannot save the refused page: %s", exc)


async def _settle_challenge(page: Page, url: str) -> bool:
    """Let the source's own bot check finish by itself, passively.

    Nothing is clicked, typed, solved, spoofed or hidden: we simply keep the page
    open the way a normal browser would and watch for the listing to replace the
    interstitial. Returns ``True`` when it did.
    """
    budget = max(0, int(settings.challenge_settle_seconds))
    if budget == 0:
        return False
    log.warning(
        "bot-check page at %s: waiting up to %ds for it to finish by itself "
        "(passive wait, no bypass)",
        url,
        budget,
    )
    started = time.monotonic()
    deadline = started + budget
    while time.monotonic() < deadline:
        try:
            await page.wait_for_timeout(1000)
            title = await page.title()
            html = await page.content()
        except Exception as exc:  # noqa: BLE001 - page/context may have gone away
            log.debug("challenge wait ended early: %s", exc)
            return False
        if not _is_interstitial(title, html):
            log.info(
                "bot-check page finished on its own after %.0fs: %s",
                time.monotonic() - started,
                url,
            )
            return True
    return False


async def load_page(page: Page, url: str) -> str:
    """Navigate to a listing and return its HTML.

    A plain refusal (401/403/429/503) is reported immediately. When the response is
    a bot-check interstitial instead, the page gets ``CHALLENGE_SETTLE_SECONDS`` to
    finish on its own before the access failure is reported.

    Raises :class:`AccessDenied` when the source refuses access, and
    :class:`PlaywrightTimeout` when the page does not load in time.
    """
    response = await page.goto(
        url, wait_until="domcontentloaded", timeout=settings.page_timeout_ms
    )
    status = response.status if response is not None else None
    if status == 404:
        raise SitemapError(f"HTTP 404 for {url}")

    title = await page.title()
    html = await page.content()
    settled = False
    if _is_interstitial(title, html):
        settled = await _settle_challenge(page, url)
        if settled:
            html = await page.content()
            title = await page.title()
            settled = not _is_interstitial(title, html)

    if not settled and (_is_interstitial(title, html) or status in BLOCK_STATUSES):
        try:  # save what the page settled to, not the pre-JavaScript shell
            html = await page.content()
            title = await page.title()
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            log.debug("cannot re-read the refused page: %s", exc)
        _dump_blocked_page(url, status, title, html)
        raise AccessDenied(
            f"HTTP {status} for {url} (title={title!r}); access refused. "
            "Stopping without bypassing."
        )

    # Ordinary JavaScript rendering: give the JSON-LD/gallery a moment to appear.
    try:
        await page.wait_for_selector(
            'script[type="application/ld+json"]',
            state="attached",
            timeout=settings.jsonld_wait_ms,
        )
    except PlaywrightTimeout:
        pass

    html = await page.content()
    title = await page.title()
    if _is_interstitial(title, html):
        _dump_blocked_page(url, status, title, html)
        raise AccessDenied(
            f"challenge/interstitial page for {url} (title={title!r}); "
            "stopping without attempting any bypass."
        )
    return html


def _mark_run(
    run_id: int,
    status: str,
    stats: RunStats | None = None,
    *,
    error: str | None = None,
    duration: float | None = None,
) -> None:
    try:
        with SessionLocal() as db:
            run = db.get(ScrapeRun, run_id)
            if run is None:
                log.error("run #%s disappeared from the database", run_id)
                return
            finish_run(
                db,
                run,
                status,
                error=error,
                duration_seconds=duration,
                **(stats.as_counts() if stats else {}),
            )
    except SQLAlchemyError as exc:
        log.error("cannot update run #%s status: %s", run_id, exc)


# ---------------------------------------------------------------------------#
# Batch persistence
# ---------------------------------------------------------------------------#
def _next_batch(run_id: int, size: int) -> list[tuple[int, str]]:
    """Take the next ``size`` pending listings of this run (never repeats them)."""
    with SessionLocal() as db:
        return [(task.id, task.listing_url) for task in pending_tasks(db, run_id, size)]


def _persist_batch(run_id: int, items: list[tuple[int, dict]]) -> list[UpsertResult]:
    """Save a whole batch (cars + queue states) in a single transaction."""
    if not items:
        return []
    with SessionLocal() as db:
        results = upsert_cars_bulk(db, [data for _, data in items])
        tasks = tasks_by_ids(db, [task_id for task_id, _ in items])
        mark_tasks_bulk(db, list(tasks.values()), "done")
        run = db.get(ScrapeRun, run_id)
        if run is not None:
            touch_run(db, run)
        db.commit()
        return results


def _record_failure(run_id: int, task_id: int, message: str) -> None:
    try:
        with SessionLocal() as db:
            task = db.get(ScrapeTask, task_id)
            if task is not None:
                mark_task(db, task, "failed", error=message[:1000])
            run = db.get(ScrapeRun, run_id)
            if run is not None:
                touch_run(db, run)
            db.commit()
    except SQLAlchemyError as exc:
        log.error("cannot record failure for task %s: %s", task_id, exc)


def _discover() -> tuple[list, list[str]]:
    """Discover sitemap URLs, prioritise targets and persist the work queue."""
    discovery = discover_listing_urls(
        settings.sitemap_index_url,
        user_agent=settings.user_agent,
        includes=settings.sitemap_includes,
        excludes=settings.sitemap_excludes,
        timeout=max(30.0, settings.page_timeout_ms / 1000),
    )
    log.info(
        "sitemap discovery: %d listing URL(s) from %d file(s), %d failure(s)",
        len(discovery.listings),
        len(discovery.sitemap_files),
        len(discovery.failures),
    )
    for failure in discovery.failures:
        log.warning("sitemap failure: %s", failure)
    return discovery.listings, discovery.sitemap_files


# ---------------------------------------------------------------------------#
# The batch loop
# ---------------------------------------------------------------------------#
async def _process_listings(
    *,
    run_id: int,
    batch_size: int,
    max_listings: int,
    fetch_next_batch: Callable[[int], list[tuple[int, str]]],
    fetch_page: Callable[[str], Awaitable[str]],
    persist_batch: Callable[[int, list[tuple[int, dict]]], list[UpsertResult]],
    stats: RunStats,
    record_failure: Callable[[int, int, str], None] | None = None,
    parse: Callable[[str, str], dict] | None = None,
    delay: float | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    concurrency: int = 1,
) -> BatchOutcome:
    """Read listings batch by batch until the queue or the budget is exhausted.

    Each batch is fetched completely, parsed, and then written in **one**
    transaction, after which the loop immediately asks the queue for the next
    batch. A refusal from the source ends the loop, but whatever was already read
    in the current batch is still saved.
    """
    record_failure = record_failure or _record_failure
    parse = parse or parse_listing
    delay = settings.request_delay_seconds if delay is None else delay
    sleep = sleep or asyncio.sleep

    concurrency = max(1, int(concurrency))
    outcome = BatchOutcome()
    processed_here = 0

    async def fetch_and_parse(task_id: int, listing_url: str) -> tuple[int, dict] | None:
        """Fetch and parse one listing; ``None`` when it is recorded as a failure."""
        try:
            html = await fetch_page(listing_url)
        except AccessDenied:
            raise
        except PlaywrightTimeout:
            stats.failed += 1
            stats.failed_urls.append(listing_url)
            log.warning("timeout after %dms: %s", settings.page_timeout_ms, listing_url)
            await asyncio.to_thread(record_failure, run_id, task_id, "navigation timeout")
            await sleep(delay)
            return None
        except SitemapError as exc:  # HTTP 404 and similar
            stats.failed += 1
            stats.failed_urls.append(listing_url)
            log.warning("unusable page %s: %s", listing_url, exc)
            await asyncio.to_thread(record_failure, run_id, task_id, str(exc))
            await sleep(delay)
            return None
        except Exception as exc:  # noqa: BLE001 - one listing must not kill the run
            stats.failed += 1
            stats.failed_urls.append(listing_url)
            log.exception("browser error on %s: %s", listing_url, exc)
            await asyncio.to_thread(
                record_failure, run_id, task_id, f"{type(exc).__name__}: {exc}"
            )
            await sleep(delay)
            return None

        try:
            data = parse(html, listing_url)
        except Exception as exc:  # noqa: BLE001 - parsing problems are per listing
            stats.failed += 1
            stats.failed_urls.append(listing_url)
            log.exception("failed to parse %s: %s", listing_url, exc)
            await asyncio.to_thread(
                record_failure, run_id, task_id, f"{type(exc).__name__}: {exc}"
            )
            await sleep(delay)
            return None

        await sleep(delay)
        return (task_id, data)

    while processed_here < max_listings:
        size = min(batch_size, max_listings - processed_here)
        batch = await asyncio.to_thread(fetch_next_batch, size)
        if not batch:
            log.info("queue empty: no pending listing left for run #%s", run_id)
            break

        stats.batches += 1
        log.info(
            "batch %d: fetching %d listing(s) | run totals: %s",
            stats.batches,
            len(batch),
            stats.summary(),
        )

        collected: list[tuple[int, dict]] = []
        if concurrency == 1:
            for position, (task_id, listing_url) in enumerate(batch, start=1):
                log.info("  [%d/%d] %s", position, len(batch), listing_url)
                try:
                    item = await fetch_and_parse(task_id, listing_url)
                except AccessDenied as exc:
                    outcome.blocked_reason = str(exc)
                    outcome.exit_code = 2
                    break
                if item is not None:
                    collected.append(item)
        else:
            stop = asyncio.Event()

            async def worker(position: int, task_id: int, listing_url: str):
                if stop.is_set():
                    return None
                log.info("  [%d/%d] %s", position, len(batch), listing_url)
                try:
                    return await fetch_and_parse(task_id, listing_url)
                except AccessDenied as exc:  # stop feeding new pages, keep what was read
                    stop.set()
                    return exc

            results = await asyncio.gather(
                *(
                    worker(position, task_id, listing_url)
                    for position, (task_id, listing_url) in enumerate(batch, start=1)
                )
            )
            for result in results:
                if isinstance(result, AccessDenied):
                    if outcome.blocked_reason is None:
                        outcome.blocked_reason = str(result)
                        outcome.exit_code = 2
                    continue
                if result is not None:
                    collected.append(result)

        if collected:
            try:
                results = await asyncio.to_thread(persist_batch, run_id, collected)
            except SQLAlchemyError as exc:
                log.error(
                    "database error while saving a batch of %d listing(s): %s",
                    len(collected),
                    exc,
                )
                outcome.error_reason = f"database error: {exc}"
                outcome.exit_code = 1
                return outcome

            for index, (_task_id, data) in enumerate(collected):
                result = results[index] if index < len(results) else None
                stats.processed += 1
                title = data.get("title") or "no title"
                if result is not None and result.created:
                    stats.new += 1
                    log.info("  new listing (%s)", title)
                elif result is not None and result.changed_any:
                    stats.updated += 1
                    log.info("  updated listing (%s)", title)
                else:
                    stats.skipped += 1
                    log.info("  unchanged, skipped (%s)", title)

            log.info(
                "batch %d saved in one transaction: %d listing(s) | run totals: %s",
                stats.batches,
                len(collected),
                stats.summary(),
            )

        processed_here += len(collected)

        if outcome.blocked_reason:
            log.warning(
                "batch %d stopped early: source refused access; "
                "%d listing(s) from this batch were saved before stopping",
                stats.batches,
                len(collected),
            )
            break

    return outcome


# ---------------------------------------------------------------------------#
# Run admission
# ---------------------------------------------------------------------------#
async def _acquire_run_plan(args: argparse.Namespace, resume: bool) -> RunPlan:
    """Get an allowed run; wait for the next window when the hourly limit is hit."""
    continuous = not args.once
    while True:
        try:
            plan = await asyncio.to_thread(
                plan_run,
                SessionLocal,
                max_runs=settings.max_runs_per_hour,
                window_minutes=60,
                resume=resume,
                stale_minutes=settings.stale_run_minutes,
                sitemap_index_url=settings.sitemap_index_url,
            )
        except SQLAlchemyError as exc:
            log.error("run limiter could not read the database: %s", exc)
            return RunPlan(allowed=False, reason="database_error")

        if plan.allowed:
            return plan

        if plan.reason == "limit_reached":
            if continuous:
                wait = _seconds_until(plan.next_allowed_at)
                log.warning(
                    "hourly run limit reached (%d/%d runs in the last 60 minutes); "
                    "waiting %.0fs until %s, then continuing automatically",
                    plan.runs_in_window,
                    settings.max_runs_per_hour,
                    wait,
                    _local_time(plan.next_allowed_at),
                )
                await asyncio.sleep(wait)
                continue
            log.warning(
                "run limit reached (%d/%d runs inside the last 60 minutes). "
                "Next allowed run at %s",
                plan.runs_in_window,
                settings.max_runs_per_hour,
                _local_time(plan.next_allowed_at),
            )
            try:
                summary = await asyncio.to_thread(runs_summary, SessionLocal)
                starts = list(summary.get("starts") or [])
            except SQLAlchemyError:
                starts = []
            log.warning(
                "nothing was scraped and no slot was used: the window already holds %d "
                "run(s), started at %s. The oldest one leaves the window at %s, and only "
                "then can a new run begin.",
                plan.runs_in_window,
                ", ".join(start[11:19] for start in starts) or "unknown",
                _local_time(plan.next_allowed_at),
            )
            return plan

        if plan.reason == "run_in_progress":
            log.warning(
                "another scraper process is still running run #%s; refusing to "
                "start a concurrent run. Stop it or wait for it to finish.",
                plan.active_run_id,
            )
            return plan

        log.warning("run not allowed: %s", plan.reason)
        return plan


async def run(args: argparse.Namespace, stats: RunStats | None = None) -> int:
    """Execute one authorized scraping run (many batches)."""
    global _logging_configured
    if not _logging_configured:
        setup_logging(args.log_level)
        _logging_configured = True

    started_at = time.monotonic()
    effective_headless = settings.headless and not args.headed
    batch_size = _effective_batch_size(args)
    concurrency = max(1, int(settings.concurrency))
    limit = _effective_limit(args)
    stats = stats if stats is not None else RunStats()

    log.info("=== DubiCars scraping run starting ===")
    log.info("database: %s", settings.masked_database_url())
    log.info(
        "settings: limit=%d runs/%dmin | batch=%d | tabs=%d | delay=%.1fs | timeout=%dms | "
        "headless=%s | max_listings_per_run=%d | resume=%s | continuous=%s",
        settings.max_runs_per_hour,
        60,
        batch_size,
        concurrency,
        settings.request_delay_seconds,
        settings.page_timeout_ms,
        effective_headless,
        limit,
        settings.resume_enabled if args.resume is None else args.resume,
        not args.once,
    )
    requested_runs = settings.max_runs_per_hour_requested
    if requested_runs and requested_runs > settings.max_runs_per_hour:
        log.warning(
            "MAX_RUNS_PER_HOUR=%d was capped to %d: the written authorization allows at "
            "most %d complete runs per rolling hour, so the extra value is ignored",
            requested_runs,
            settings.max_runs_per_hour,
            AUTHORIZED_MAX_RUNS_PER_HOUR,
        )
    log.info(
        "throughput: up to ~%d listing(s)/hour (%d tab(s) at %.1fs delay each); "
        "one run reads up to %d, the %d run(s)/hour cap is unchanged",
        settings.listing_throughput_per_hour,
        concurrency,
        settings.request_delay_seconds,
        limit,
        settings.max_runs_per_hour,
    )

    try:
        check_database()
    except DatabaseUnavailable as exc:
        log.error("%s", exc)
        return 1
    try:
        init_db()
    except SQLAlchemyError as exc:
        log.error("database schema initialization failed: %s", exc)
        return 1

    resume = settings.resume_enabled if args.resume is None else args.resume
    plan = await _acquire_run_plan(args, resume)
    if not plan.allowed:
        return 1 if plan.reason == "database_error" else 0

    run_row = plan.run
    assert run_row is not None
    run_id = run_row.id
    log.info(
        "run #%s %s (%d/%d runs used in the last 60 minutes)",
        run_id,
        "resumed" if plan.resumed else "started",
        plan.runs_in_window,
        settings.max_runs_per_hour,
    )

    # ------------------------------------------------------------------ tasks
    try:
        if plan.resumed:
            with SessionLocal() as db:
                stats.discovered = count_tasks(db, run_id)
                done = count_tasks(db, run_id, "done")
                failed = count_tasks(db, run_id, "failed")
                pending = count_tasks(db, run_id, "pending")
            log.info(
                "resume: %d/%d listing(s) already done, %d failed, %d pending for this run",
                done,
                stats.discovered,
                failed,
                pending,
            )
            stats.processed = done
            stats.failed = failed
        else:
            log.info("discovering listing URLs from %s", settings.sitemap_index_url)
            listings, sitemap_files = await asyncio.to_thread(_discover)
            stats.discovered = len(listings)
            if not listings:
                log.warning("no listing URLs discovered; nothing to scrape")
                _mark_run(run_id, "completed", stats, duration=time.monotonic() - started_at)
                return 0
            with SessionLocal() as db:
                targets = prioritize_listing_urls(db, [entry.loc for entry in listings], limit)
                added = create_tasks(db, run_id, targets)
                run_row_db = db.get(ScrapeRun, run_id)
                if run_row_db is not None:
                    run_row_db.listings_discovered = stats.discovered
                    run_row_db.sitemap_files = sitemap_files
                    touch_run(db, run_row_db)
                db.commit()
                pending = count_tasks(db, run_id, "pending")
            log.info(
                "queued %d listing(s) in %d batch(es) of %d (out of %d discovered)",
                added,
                (pending + batch_size - 1) // batch_size,
                batch_size,
                stats.discovered,
            )
    except AccessDenied as exc:
        log.error("%s", exc)
        _mark_run(run_id, "failed", stats, error=str(exc), duration=time.monotonic() - started_at)
        return 2
    except SitemapError as exc:
        log.error("sitemap discovery failed: %s", exc)
        _mark_run(run_id, "failed", stats, error=str(exc), duration=time.monotonic() - started_at)
        return 1
    except SQLAlchemyError as exc:
        log.error("database error while preparing the run: %s", exc)
        _mark_run(run_id, "failed", stats, error=str(exc), duration=time.monotonic() - started_at)
        return 1

    if args.discover_only:
        log.info("--discover-only: %d listing(s) queued, browser not started", pending)
        _mark_run(run_id, "completed", stats, duration=time.monotonic() - started_at)
        return 0
    if not pending:
        log.info("no pending listings for this run")
        _mark_run(run_id, "completed", stats, duration=time.monotonic() - started_at)
        return 0

    # ---------------------------------------------------------------- browser
    status = "completed"
    failure_reason: str | None = None
    exit_code = 0
    headless = effective_headless
    browser: Browser | None = None
    context: BrowserContext | None = None
    outcome = BatchOutcome()

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=headless)
            context = await browser.new_context(
                user_agent=settings.user_agent,
                viewport={"width": 1366, "height": 900},
            )
            context.set_default_navigation_timeout(settings.page_timeout_ms)
            context.set_default_timeout(settings.page_timeout_ms)
            page_pool: asyncio.Queue[Page] = asyncio.Queue()
            for _ in range(concurrency):
                page_pool.put_nowait(await context.new_page())
            if concurrency > 1:
                log.info(
                    "%d tab(s) in parallel: request rate up to %.1f page(s)/second",
                    concurrency,
                    concurrency / max(settings.request_delay_seconds, 0.1),
                )

            async def fetch_page(url: str) -> str:
                page = await page_pool.get()
                try:
                    return await load_page(page, url)
                finally:
                    page_pool.put_nowait(page)

            outcome = await _process_listings(
                run_id=run_id,
                batch_size=batch_size,
                max_listings=limit,
                fetch_next_batch=lambda size: _next_batch(run_id, size),
                fetch_page=fetch_page,
                persist_batch=_persist_batch,
                stats=stats,
                concurrency=concurrency,
            )

            if outcome.blocked_reason:
                log.error("ACCESS BLOCKED: %s", outcome.blocked_reason)
                log.error(
                    "Stopping the run. No Cloudflare/CAPTCHA bypass will be attempted."
                )
                if headless:
                    log.error(
                        "Headless Chromium was challenged. Authorized users can retry with "
                        "HEADLESS=false in .env (or --headed); that run still counts toward "
                        "the hourly limit. Repeated challenges mean DubiCars must allowlist "
                        "this integration."
                    )
                status = "failed"
                failure_reason = outcome.blocked_reason
                exit_code = 2
            elif outcome.error_reason:
                status = "failed"
                failure_reason = outcome.error_reason
                exit_code = 1
    except (KeyboardInterrupt, asyncio.CancelledError):
        status = "interrupted"
        failure_reason = "interrupted by user"
        exit_code = 130
        log.warning("interrupted; progress is saved and the run can be resumed")
    finally:
        # Close explicitly on the normal path; on error paths Playwright's own
        # context manager may already have closed these, so stay quiet there.
        for resource in (context, browser):
            if resource is None:
                continue
            try:
                await resource.close()
            except Exception as exc:  # noqa: BLE001 - cleanup must not raise
                log.debug("cleanup: %s", exc)

    duration = time.monotonic() - started_at
    _mark_run(run_id, status, stats, error=failure_reason, duration=duration)

    log.info("=== run #%s %s in %.1fs ===", run_id, status, duration)
    log.info(
        "summary: discovered=%d %s",
        stats.discovered,
        stats.summary(),
    )
    if stats.failed_urls:
        log.warning("failed URLs (%d):", len(stats.failed_urls))
        for url in stats.failed_urls:
            log.warning("  - %s", url)
    return exit_code


async def run_continuous(args: argparse.Namespace) -> int:
    """Run authorized runs back to back until stopped or there is no work left."""
    totals = RunStats()
    authorized_runs = 0
    idle_runs = 0
    continuous = not args.once

    try:
        while True:
            round_stats = RunStats()
            code = await run(args, round_stats)
            totals.absorb(round_stats)

            if code != 0:
                log.error("stopping after exit code %d", code)
                return code

            authorized_runs += 1
            if args.max_runs is not None and authorized_runs >= args.max_runs:
                log.info("--max-runs %d reached; stopping", args.max_runs)
                return 0
            if not continuous or args.discover_only:
                return 0

            if round_stats.processed == 0:
                idle_runs += 1
                if idle_runs >= 2:
                    log.warning(
                        "two consecutive runs processed no listing; stopping "
                        "(nothing left to do or access is refused)"
                    )
                    return 0
            else:
                idle_runs = 0

            log.info(
                "continuous mode: starting the next run | session totals: %s",
                totals.summary(),
            )
            await asyncio.sleep(max(1.0, min(settings.request_delay_seconds, 30.0)))
    finally:
        log.info("session summary: %s", totals.summary())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DubiCars used-car scraper")
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="override MAX_LISTINGS_PER_RUN for this execution",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="listings fetched and committed per database batch (default BATCH_SIZE=10)",
    )
    parser.add_argument(
        "--discover-only",
        action="store_true",
        help="discover and queue listing URLs without opening a browser",
    )
    parser.add_argument(
        "--headed",
        action="store_true",
        help="run Chromium with a visible window (overrides HEADLESS)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="stop after one authorized run instead of continuing automatically",
    )
    parser.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="stop continuous mode after this many authorized runs",
    )
    parser.add_argument("--log-level", default=None, help="DEBUG/INFO/WARNING/ERROR")
    resume_group = parser.add_mutually_exclusive_group()
    resume_group.add_argument(
        "--resume", dest="resume", action="store_true", default=None, help="force resume"
    )
    resume_group.add_argument(
        "--no-resume", dest="resume", action="store_false", help="start a fresh run"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run_continuous(args))
    except KeyboardInterrupt:
        log.warning("stopped by user")
        return 130


if __name__ == "__main__":
    sys.exit(main())
