"""load_page(): a bot-check page gets a passive settle window, a refusal does not."""

from __future__ import annotations

import asyncio

import pytest

from app import scraper as scraper_module
from app.sitemap import AccessDenied

CHALLENGE = (
    "Just a moment...",
    "<html><head><title>Just a moment...</title></head>"
    "<body>Enable JavaScript and cookies to continue</body></html>",
)
LISTING = (
    "2016 Porsche Cayenne | DubiCars",
    '<html><head><title>2016 Porsche Cayenne</title>'
    '<script type="application/ld+json">{"@type":"Car"}</script>'
    "</head><body>listing body</body></html>",
)


class FakeResponse:
    def __init__(self, status: int) -> None:
        self.status = status


class FakePage:
    """Minimal Playwright page whose document can change after N polls."""

    def __init__(
        self,
        status: int,
        first: tuple[str, str],
        later: tuple[str, str] | None = None,
        *,
        change_after: int = 1,
    ) -> None:
        self._status = status
        self._first = first
        self._later = later or first
        self._change_after = change_after
        self.polls = 0

    async def goto(self, url: str, **kwargs) -> FakeResponse:
        return FakeResponse(self._status)

    async def wait_for_timeout(self, ms: int) -> None:
        self.polls += 1

    async def wait_for_selector(self, *args, **kwargs) -> None:
        return None

    def _document(self) -> tuple[str, str]:
        return self._first if self.polls < self._change_after else self._later

    async def title(self) -> str:
        return self._document()[0]

    async def content(self) -> str:
        return self._document()[1]


@pytest.fixture(autouse=True)
def _quiet_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(scraper_module.settings, "block_dump_html", False)
    monkeypatch.setattr(scraper_module.settings, "challenge_settle_seconds", 15)
    monkeypatch.setattr(scraper_module.settings, "block_dump_dir", str(tmp_path))


def test_interstitial_that_clears_is_used():
    page = FakePage(403, CHALLENGE, LISTING, change_after=1)

    html = asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    assert "listing body" in html
    assert page.polls == 1


def test_interstitial_that_never_clears_reports_access_denied(monkeypatch):
    monkeypatch.setattr(scraper_module.settings, "challenge_settle_seconds", 2)
    page = FakePage(403, CHALLENGE, CHALLENGE, change_after=999)

    with pytest.raises(AccessDenied) as excinfo:
        asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    assert "403" in str(excinfo.value)
    assert page.polls >= 1


def test_settle_zero_reports_the_block_immediately(monkeypatch):
    monkeypatch.setattr(scraper_module.settings, "challenge_settle_seconds", 0)
    page = FakePage(403, CHALLENGE)

    with pytest.raises(AccessDenied):
        asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    assert page.polls == 0


def test_plain_403_without_interstitial_is_not_waited_for():
    page = FakePage(403, ("Forbidden", "<html><body>refused</body></html>"))

    with pytest.raises(AccessDenied):
        asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    assert page.polls == 0


def test_normal_page_is_returned_unchanged():
    page = FakePage(200, LISTING)

    html = asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    assert "listing body" in html
    assert page.polls == 0


def test_refused_page_is_saved_when_dumping_is_on(monkeypatch, tmp_path):
    monkeypatch.setattr(scraper_module.settings, "block_dump_html", True)
    monkeypatch.setattr(scraper_module.settings, "challenge_settle_seconds", 0)
    page = FakePage(403, CHALLENGE)

    with pytest.raises(AccessDenied):
        asyncio.run(scraper_module.load_page(page, "https://example.test/car"))

    saved = list(tmp_path.glob("blocked-*.html"))
    assert len(saved) == 1
    text = saved[0].read_text(encoding="utf-8")
    assert "https://example.test/car" in text
    assert "Just a moment" in text
