from __future__ import annotations

from datetime import datetime, timezone

from app.api import _serialize
from app.models import Car


def _car() -> Car:
    return Car(
        id=7,
        listing_url="https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html",
        source_id="61888",
        title="2004 Ferrari 456 M GTA",
        make="Ferrari",
        model="456 M GTA",
        year=2004,
        price=185000,
        currency="AED",
        mileage_km=62000,
        image_urls=["https://cdn.dubicars.com/1.jpg"],
        description="Full history",
        specifications={"regional_specs": "GCC Specs"},
        raw_data={"jsonld": []},
        first_seen_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        last_seen_at=datetime(2026, 11, 29, tzinfo=timezone.utc),
    )


def test_list_payload_keeps_existing_keys_and_adds_new_ones():
    payload = _serialize(_car())

    # Keys the original API already returned must still be present.
    for key in (
        "id",
        "title",
        "make",
        "model",
        "year",
        "price",
        "currency",
        "mileage_km",
        "listing_url",
        "image_urls",
        "description",
        "last_seen_at",
    ):
        assert key in payload

    assert payload["price"] == 185000.0
    assert payload["image_urls"] == ["https://cdn.dubicars.com/1.jpg"]
    assert payload["year"] == 2004
    assert "raw_data" not in payload


def test_detail_payload_includes_debug_fields():
    payload = _serialize(_car(), full=True)

    assert payload["specifications"] == {"regional_specs": "GCC Specs"}
    assert payload["raw_data"] == {"jsonld": []}
