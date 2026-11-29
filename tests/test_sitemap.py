from __future__ import annotations

import pytest

from app.sitemap import (
    AccessDenied,
    discover_listing_urls,
    extract_listing_entries,
    is_listing_url,
    normalize_listing_url,
    parse_sitemap,
    select_car_sitemaps,
    sort_listings,
    source_id_from_url,
)

INDEX_URL = "https://www.dubicars.com/sitemap.xml"
CAR_LISTINGS = "https://www.dubicars.com/sitemap-car-listings-1.xml"
USED_CARS_1 = "https://www.dubicars.com/sitemap-used-cars-1.xml"
USED_CARS_2 = "https://www.dubicars.com/sitemap-used-cars-2.xml"


def test_parse_sitemap_index(fixture_text):
    entries, is_index = parse_sitemap(fixture_text("sitemap_index.xml"))

    assert is_index is True
    assert len(entries) == 7
    assert entries[0].loc == "https://www.dubicars.com/sitemap-general-1.xml"
    assert entries[3].loc == CAR_LISTINGS
    assert entries[3].lastmod is not None


def test_select_car_sitemaps_drops_irrelevant_files():
    locations = [
        "https://www.dubicars.com/sitemap-general-1.xml",
        "https://www.dubicars.com/sitemap-used-cars-1.xml",
        "https://www.dubicars.com/sitemap-car-listings-1.xml",
        "https://www.dubicars.com/sitemap-used-cars-ar-1.xml",
        "https://www.dubicars.com/sitemap-car-listings-ar-1.xml",
        "https://www.dubicars.com/sitemap-dealers-1.xml",
        "https://www.dubicars.com/sitemap-new-cars-1.xml",
    ]

    selected = select_car_sitemaps(
        locations,
        includes=("car-listings", "used-cars"),
        excludes=("-ar-", "dealers", "new-cars", "general"),
    )

    assert selected == [
        "https://www.dubicars.com/sitemap-used-cars-1.xml",
        "https://www.dubicars.com/sitemap-car-listings-1.xml",
    ]


def test_parse_urlset_is_not_index(fixture_text):
    entries, is_index = parse_sitemap(fixture_text("sitemap_car_listings.xml"))

    assert is_index is False
    assert len(entries) == 9


def test_extract_listing_entries_keeps_only_authorized_details(fixture_text):
    entries, _ = parse_sitemap(fixture_text("sitemap_car_listings.xml"))

    found = extract_listing_entries(entries)

    assert {entry.loc for entry in found} == {
        "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html",
        "https://www.dubicars.com/2007-mercedes-benz-s600-large-126799.html",
        "https://www.dubicars.com/2012-land-rover-range-rover-sport-194295.html",
    }
    # The http:// + non-www duplicate was normalised, so only 3 unique URLs remain.
    assert len(found) == 3


def test_category_sitemap_has_no_listings(fixture_text):
    entries, _ = parse_sitemap(fixture_text("sitemap_used_cars.xml"))

    assert len(entries) == 4
    assert extract_listing_entries(entries) == []


@pytest.mark.parametrize(
    "url",
    [
        "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html",
        "https://dubicars.com/2012-land-rover-range-rover-sport-194295.html",
        "http://www.dubicars.com/2007-mercedes-benz-s600-large-126799.html?utm=x",
    ],
)
def test_is_listing_url_accepts_details(url):
    assert is_listing_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "https://www.dubicars.com/dubai/used",
        "https://www.dubicars.com/dubai/used/ferrari/year-2004",
        "https://www.dubicars.com/",
        "https://www.dubicars.com/ferrari.html",
        "https://www.dubicars.com/static/logo.png",
        "https://www.example.com/2004-ferrari-456-m-gta-99999.html",
        "ftp://www.dubicars.com/2004-ferrari-456-m-gta-61888.html",
    ],
)
def test_is_listing_url_rejects_out_of_scope(url):
    assert is_listing_url(url) is False
    assert normalize_listing_url(url) is None


def test_normalize_listing_url_drops_query_and_forces_https():
    assert (
        normalize_listing_url(
            "http://dubicars.com/2004-ferrari-456-m-gta-61888.html?utm_source=x#gallery"
        )
        == "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html"
    )


def test_source_id_extracted_from_url():
    assert source_id_from_url("https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html") == "61888"
    assert source_id_from_url("https://www.dubicars.com/dubai/used") is None


def test_sort_listings_puts_lastmod_first_then_newest_id():
    entries, _ = parse_sitemap(
        """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <url><loc>https://www.dubicars.com/a-car-10.html</loc></url>
        <url><loc>https://www.dubicars.com/b-car-99.html</loc></url>
        <url><loc>https://www.dubicars.com/c-car-5.html</loc>
             <lastmod>2026-11-27</lastmod></url>
        </urlset>"""
    )

    ordered = sort_listings(extract_listing_entries(entries))

    assert [entry.source_id for entry in ordered] == ["5", "99", "10"]


def test_discover_listing_urls_uses_index_dynamically(fixture_text):
    documents = {
        INDEX_URL: fixture_text("sitemap_index.xml"),
        CAR_LISTINGS: fixture_text("sitemap_car_listings.xml"),
        USED_CARS_1: fixture_text("sitemap_used_cars.xml"),
        USED_CARS_2: fixture_text("sitemap_used_cars.xml"),
    }
    requested: list[str] = []

    def fake_fetch(url, user_agent, timeout):
        requested.append(url)
        return documents[url]

    result = discover_listing_urls(INDEX_URL, user_agent="test-agent", fetch=fake_fetch)

    assert len(result.listings) == 3
    assert set(result.sitemap_files) == {CAR_LISTINGS, USED_CARS_1, USED_CARS_2}
    assert requested[0] == INDEX_URL
    assert result.failures == []
    # 194295 carries a lastmod, so it is queued first.
    assert result.listings[0].source_id == "194295"
    assert result.urls[0].startswith("https://www.dubicars.com/2012-land-rover")
    # Category-only sitemaps must not leak URLs into the queue.
    assert all(url.endswith(".html") for url in result.urls)


def test_discover_propagates_access_denied():
    def denying_fetch(url, user_agent, timeout):
        raise AccessDenied("HTTP 403")

    with pytest.raises(AccessDenied):
        discover_listing_urls(INDEX_URL, user_agent="test-agent", fetch=denying_fetch)


def test_discover_reports_unreadable_child_sitemap(fixture_text):
    from app.sitemap import SitemapError

    def flaky_fetch(url, user_agent, timeout):
        if url == INDEX_URL:
            return fixture_text("sitemap_index.xml")
        if url == CAR_LISTINGS:
            return fixture_text("sitemap_car_listings.xml")
        raise SitemapError("HTTP 500")

    result = discover_listing_urls(
        INDEX_URL, user_agent="test-agent", fetch=flaky_fetch
    )

    assert len(result.listings) == 3
    assert len(result.failures) == 2  # the two used-cars sitemaps
