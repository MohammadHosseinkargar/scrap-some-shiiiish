"""Parallel tabs inside one batch (CONCURRENCY > 1)."""

from __future__ import annotations

import asyncio

from app import scraper as scraper_module
from app.scraper import RunStats, _process_listings
from app.sitemap import AccessDenied

URL = "https://www.dubicars.com/car-{i}-1.html"


async def _no_sleep(_seconds: float) -> None:
    return None


def _payload(url: str) -> dict:
    return {"listing_url": url, "title": f"Listing {url}", "price": None}


def _run(*, urls, fetch_page, concurrency, batch_size=10):
    stats = RunStats()
    saved: list[dict] = []
    queue = [(index, url) for index, url in enumerate(urls, start=1)]

    def fetch_next_batch(size: int):
        chunk, queue[:] = queue[:size], queue[size:]
        return chunk

    def persist_batch(_run_id, items):
        saved.extend(data for _task_id, data in items)
        return []

    # keep the DB out of it: task-state writes are not what this file tests
    def record_failure(*_args, **_kwargs):
        return None

    async def scenario():
        return await _process_listings(
            run_id=1,
            batch_size=batch_size,
            max_listings=len(urls),
            fetch_next_batch=fetch_next_batch,
            fetch_page=fetch_page,
            persist_batch=persist_batch,
            stats=stats,
            record_failure=record_failure,
            parse=lambda html, url: _payload(url),
            delay=0,
            sleep=_no_sleep,
            concurrency=concurrency,
        )

    return asyncio.run(scenario()), stats, saved


def test_batch_is_fetched_by_several_tabs_at_once():
    urls = [URL.format(i=i) for i in range(8)]
    inflight = {"now": 0, "max": 0}

    async def fetch(_url: str) -> str:
        inflight["now"] += 1
        inflight["max"] = max(inflight["max"], inflight["now"])
        await asyncio.sleep(0.01)
        inflight["now"] -= 1
        return "<html></html>"

    outcome, stats, saved = _run(urls=urls, fetch_page=fetch, concurrency=4)

    assert outcome.exit_code == 0
    assert inflight["max"] > 1  # requests really overlapped
    assert stats.processed == len(urls)
    assert len(saved) == len(urls)


def test_single_tab_stays_sequential():
    urls = [URL.format(i=i) for i in range(5)]
    inflight = {"now": 0, "max": 0}

    async def fetch(_url: str) -> str:
        inflight["now"] += 1
        inflight["max"] = max(inflight["max"], inflight["now"])
        await asyncio.sleep(0)
        inflight["now"] -= 1
        return "<html></html>"

    _run(urls=urls, fetch_page=fetch, concurrency=1)

    assert inflight["max"] == 1


def test_block_during_parallel_batch_keeps_what_was_read():
    urls = [URL.format(i=i) for i in range(6)]

    async def fetch(url: str) -> str:
        if url.endswith("car-5-1.html"):
            raise AccessDenied(f"HTTP 403 for {url}; access refused.")
        return "<html></html>"

    outcome, stats, saved = _run(urls=urls, fetch_page=fetch, concurrency=3)

    assert outcome.blocked_reason is not None
    assert outcome.exit_code == 2
    assert len(saved) == 5  # the five listings read before the refusal are kept
    assert stats.processed == len(saved)


def test_throughput_counts_the_tabs(monkeypatch):
    monkeypatch.setattr(scraper_module.settings, "request_delay_seconds", 1.0)
    monkeypatch.setattr(scraper_module.settings, "concurrency", 4)

    assert scraper_module.settings.listing_throughput_per_hour == 14400
