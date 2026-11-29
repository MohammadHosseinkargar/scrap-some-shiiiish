from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.parse import (
    clean_text,
    extract_specs,
    normalize_spec_key,
    parse_datetime,
    parse_float,
    parse_int,
    parse_listing,
    parse_mileage_km,
    parse_year,
)

FERRARI_URL = "https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html"
LAND_CRUISER_URL = "https://www.dubicars.com/2018-toyota-land-cruiser-vxr-194295.html"
PATROL_URL = "https://www.dubicars.com/2021-nissan-patrol-platinum-771234.html"
MYSTERY_URL = "https://www.dubicars.com/2020-mystery-car-123456.html"


def test_full_jsonld_listing(fixture_text):
    data = parse_listing(fixture_text("listing_full.html"), FERRARI_URL)

    assert data["listing_url"] == FERRARI_URL
    assert data["source_id"] == "61888"
    assert data["title"] == "2004 Ferrari 456 M GTA"
    assert data["make"] == "Ferrari"
    assert data["model"] == "456 M GTA"
    assert data["year"] == 2004
    assert data["price"] == 185000.0
    assert data["currency"] == "AED"
    assert data["mileage_km"] == 62000
    assert data["transmission"] == "Automatic"
    assert data["fuel_type"] == "Petrol"
    assert data["body_type"] == "Coupe"
    assert data["exterior_color"] == "Red"
    assert data["interior_color"] == "Tan Leather"
    assert data["engine_capacity"] == "5.5L"
    assert data["cylinders"] == 12
    assert data["horsepower"] == 436
    assert data["location"] == "Dubai"
    assert data["dealer_name"] == "Dubai Prestige Motors"
    assert data["dealer_phone"] == "+971 4 123 4567"
    assert data["listing_status"] == "available"
    assert data["published_at"] == datetime(2026, 11, 20, 9, 15, tzinfo=timezone(timedelta(hours=4)))
    assert "full service history" in data["description"]
    assert data["specifications"]["regional_specs"] == "GCC Specs"
    assert data["specifications"]["make"] == "Ferrari"
    assert data["raw_data"]["jsonld"], "raw JSON-LD must be preserved for debugging"
    assert data["raw_data"]["specs"]["interior_color"] == "Tan Leather"


def test_jsonld_graph_and_image_objects_are_handled(fixture_text):
    data = parse_listing(fixture_text("listing_full.html"), FERRARI_URL)
    images = data["image_urls"]

    assert "https://cdn.dubicars.com/images/61888/1.jpg" in images
    assert "https://cdn.dubicars.com/images/61888/2.jpg" in images
    assert "https://cdn.dubicars.com/images/61888/gallery-1.jpg" in images
    # relative data-original resolved against the listing URL
    assert "https://www.dubicars.com/images/61888/gallery-2.jpg" in images
    # largest srcset candidate wins
    assert "https://cdn.dubicars.com/images/61888/gallery-3-1280.jpg" in images
    assert "https://cdn.dubicars.com/images/61888/gallery-3-640.jpg" not in images
    assert "https://cdn.dubicars.com/images/61888/og-cover.jpg" in images
    assert not any("logo" in url for url in images)
    assert not any(url.startswith("data:") for url in images)


def test_og_and_html_fallbacks(fixture_text):
    data = parse_listing(fixture_text("listing_og_only.html"), LAND_CRUISER_URL)

    assert data["title"] == "2018 Toyota Land Cruiser VXR"
    assert data["year"] == 2018
    assert data["price"] == 210000.0
    assert data["currency"] == "AED"
    assert data["mileage_km"] == 87500
    assert data["transmission"] == "Automatic"
    assert data["fuel_type"] == "Petrol"
    assert data["body_type"] == "SUV"
    assert data["exterior_color"] == "White"
    assert data["engine_capacity"] == "4.0L"
    assert data["location"] == "Sharjah"
    assert data["dealer_name"] == "Al Futtaim Motors"
    assert data["dealer_phone"] == "+971 6 000 1111"
    assert data["source_id"] == "194295"
    assert data["specifications"]["doors"] == "5"
    # No make/model evidence on this page: nothing is invented.
    assert data["make"] is None
    assert data["model"] is None
    assert data["listing_status"] is None


def test_og_only_images_include_lazy_attributes(fixture_text):
    data = parse_listing(fixture_text("listing_og_only.html"), LAND_CRUISER_URL)
    images = data["image_urls"]

    assert "https://cdn.dubicars.com/images/194295/lazy-1.jpg" in images
    assert "https://cdn.dubicars.com/images/194295/lazy-2.jpg" in images
    assert "https://www.dubicars.com/images/194295/cover.jpg" in images
    assert not any("spinner" in url for url in images)


def test_jsonld_array_and_aggregate_offer(fixture_text):
    data = parse_listing(fixture_text("listing_jsonld_array.html"), PATROL_URL)

    assert data["title"] == "2021 Nissan Patrol Platinum"
    assert data["make"] == "Nissan"
    assert data["year"] == 2021
    assert data["price"] == 279000.0
    assert data["currency"] == "AED"
    assert data["source_id"] == "771234"
    assert data["listing_status"] == "sold"
    assert "https://cdn.dubicars.com/images/771234/main.jpg" in data["image_urls"]


def test_missing_fields_stay_empty(fixture_text):
    data = parse_listing(fixture_text("listing_missing_fields.html"), MYSTERY_URL)

    assert data["title"] == "Mystery Car"
    for field in (
        "price",
        "mileage_km",
        "year",
        "make",
        "model",
        "transmission",
        "fuel_type",
        "body_type",
        "exterior_color",
        "interior_color",
        "engine_capacity",
        "cylinders",
        "horsepower",
        "location",
        "dealer_name",
        "listing_status",
        "published_at",
    ):
        assert data[field] is None, f"{field} must stay None when absent"
    assert data["image_urls"] == []
    assert data["specifications"] is None
    assert data["raw_data"]["jsonld"]


def test_title_suffix_is_stripped(fixture_text):
    data = parse_listing(fixture_text("listing_og_only.html"), LAND_CRUISER_URL)
    assert "DubiCars" not in (data["title"] or "")


REAL_URL = "https://www.dubicars.com/2019-mercedes-benz-e-200-coupe-e200-coupe-1055341.html"


def test_real_page_structure(fixture_text):
    """Structure copied from a live listing: gallery li.carImageItem, .seller-intro,
    JSON-LD brand/model as bare @id references, price in USD."""
    data = parse_listing(fixture_text("listing_gallery_real.html"), REAL_URL)

    assert data["source_id"] == "1055341"
    assert data["title"] == "Mercedes Benz E 200 Coupe E200 Coupe"
    assert data["make"] == "Mercedes Benz"
    assert data["model"] == "E 200 Coupe"
    assert data["year"] == 2019
    assert data["price"] == 24250.0
    assert data["currency"] == "USD"
    assert data["mileage_km"] == 141000
    assert data["body_type"] == "Coupe"
    assert data["transmission"] == "Automatic"
    assert data["fuel_type"] == "Petrol"
    assert data["exterior_color"] == "White"
    assert data["interior_color"] == "Other color"
    assert data["location"] == "Sharjah"
    assert data["listing_status"] == "available"
    assert data["dealer_name"] == "Ali Alali"
    assert data["dealer_info"]["url"].endswith("/dealers/dubai-private-sellers-1623")
    assert data["specifications"]["doors"] == "4 Doors"
    assert data["specifications"]["seats"] == "4 seater"
    # Engine data is absent on this listing and must stay empty.
    assert data["engine_capacity"] is None
    assert data["horsepower"] is None


def test_real_page_gallery_excludes_site_chrome(fixture_text):
    data = parse_listing(fixture_text("listing_gallery_real.html"), REAL_URL)
    images = data["image_urls"]

    assert len(images) == 3
    assert images[0].endswith("private-sellers/d49b038c-2c6f-4669-8339-ce82365cc5b2.jpg")
    assert "/w_1300x760/" in images[0]
    for junk in ("logo", "flags", "mcusercontent", "app-icon", "googlePlay", "badge"):
        assert not any(junk.lower() in url.lower() for url in images), junk


def test_invalid_html_does_not_raise():
    data = parse_listing("<html><body><p>broken", FERRARI_URL)

    assert data["listing_url"] == FERRARI_URL
    assert data["source_id"] == "61888"
    assert data["image_urls"] == []


def test_numeric_helpers():
    assert parse_int("12 cylinders") == 12
    assert parse_int(None) is None
    assert parse_float("AED 185,000") == 185000.0
    assert parse_float("279,000") == 279000.0
    assert parse_float("call us") is None
    assert parse_year("2004") == 2004
    assert parse_year("Year: 2019 model") == 2019
    assert parse_year("n/a") is None
    assert parse_mileage_km({"value": 62000, "unitCode": "KMT"}) == 62000
    assert parse_mileage_km({"value": 100, "unitCode": "SMI"}) == 161
    assert parse_mileage_km("87,500 km") == 87500
    assert parse_mileage_km("100 miles") == 161


def test_datetime_parsing():
    assert parse_datetime("2026-11-20T09:15:00+04:00").tzinfo is not None
    assert parse_datetime("2026-11-20").year == 2026
    assert parse_datetime("not a date") is None
    assert parse_datetime(None) is None


def test_clean_text_and_spec_keys():
    assert clean_text("  Dubai\n  UAE ") == "Dubai UAE"
    assert clean_text("") is None
    assert normalize_spec_key("Exterior Color:") == "exterior_color"
    assert normalize_spec_key("No. of Cylinders") == "no_of_cylinders"


def test_specs_from_definition_list_and_table():
    html = """
    <html><body>
      <dl><dt>Make</dt><dd>BMW</dd><dt>Transmission</dt><dd>Automatic</dd></dl>
      <table><tr><th>Year</th><td>2020</td></tr></table>
    </body></html>
    """
    from bs4 import BeautifulSoup

    specs = extract_specs(BeautifulSoup(html, "html.parser"))

    assert specs == {"make": "BMW", "transmission": "Automatic", "year": "2020"}
