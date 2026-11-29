"""Regression tests for the current DubiCars listing markup (Mazda 6 page).

The fixture mirrors the live HTML exactly: a protocol-relative hero image with
``fetchpriority="high"``, the amount wrapped in a currency icon block
(``aria-label="AED"``), the ``ul.grid-cols-overview`` label/value grid, and the
mobile ``section.info-panel`` with year/kilometers. It contains **no JSON-LD**,
so every assertion here exercises the HTML fallbacks.
"""

from __future__ import annotations

from app.parse import parse_listing

MAZDA_URL = "https://www.dubicars.com/2025-mazda-6-1055336.html"
HERO_IMAGE = (
    "https://www.dubicars.com/images/fa8aa5/w_1300x760/"
    "ht-gulnora-mukhedinova/2eddb457-71a8-42a7-8102-ddbba824eacb.jpeg"
)


def _data(fixture_text) -> dict:
    return parse_listing(fixture_text("listing_mazda6_real.html"), MAZDA_URL)


def test_price_and_currency_come_from_the_visible_price_block(fixture_text):
    data = _data(fixture_text)

    assert data["price"] == 65500.0
    assert data["currency"] == "AED"


def test_hero_image_is_taken_and_the_largest_width_wins(fixture_text):
    data = _data(fixture_text)

    assert data["image_urls"] == [HERO_IMAGE]
    assert not any(url.endswith(".png") for url in data["image_urls"])


def test_overview_spec_grid_is_parsed(fixture_text):
    specs = _data(fixture_text)["specifications"]

    assert specs["model_year"] == "2025"
    assert specs["kilometers"] == "87,063 Kms"
    assert specs["regional_specs"] == "GCC"
    assert specs["body_type"] == "Sedan"
    assert specs["fuel_type"] == "Petrol"
    assert specs["engine_capacity"] == "2.5L"
    assert specs["cylinders"] == "4"
    assert specs["horsepower"] == "185 HP"
    assert specs["transmission"] == "Automatic"
    assert specs["drive_type"] == "Front Wheel Drive"
    assert specs["steering_side"] == "Left hand"
    assert specs["seats"] == "5 seater"
    assert specs["doors"] == "4 Doors"
    assert specs["color"] == "White"
    assert specs["interior_color"] == "Beige"


def test_listing_fields_from_that_markup(fixture_text):
    data = _data(fixture_text)

    assert data["source_id"] == "1055336"
    assert data["title"] == "Mazda 6 CORE"
    assert data["year"] == 2025
    assert data["mileage_km"] == 87063
    assert data["body_type"] == "Sedan"
    assert data["transmission"] == "Automatic"
    assert data["fuel_type"] == "Petrol"
    assert data["exterior_color"] == "White"
    assert data["interior_color"] == "Beige"
    assert data["engine_capacity"] == "2.5L"
    assert data["cylinders"] == 4
    assert data["horsepower"] == 185
    # Nothing is invented for fields the page does not show.
    assert data["make"] is None
    assert data["model"] is None
