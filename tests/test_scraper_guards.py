from __future__ import annotations

import pytest

from app.scraper import _looks_blocked


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_refusal_statuses_are_treated_as_blocked(status):
    assert _looks_blocked(status, "Used cars", "<html>normal page</html>") is True


def test_cloudflare_challenge_page_is_detected():
    html = (
        "<html><head><title>Just a moment...</title></head>"
        "<body><div id='cf-chl-widget'>Checking your browser</div></body></html>"
    )
    assert _looks_blocked(200, "Just a moment...", html) is True


def test_ordinary_listing_page_is_not_blocked():
    html = "<html><body><h1>2004 Ferrari 456 M GTA</h1></body></html>"
    assert _looks_blocked(200, "2004 Ferrari 456 M GTA | DubiCars", html) is False


def test_missing_status_with_normal_page_is_not_blocked():
    assert _looks_blocked(None, "Listing", "<html><body>ok</body></html>") is False
