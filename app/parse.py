"""Listing HTML parsing.

Priority order for every field:

1. JSON-LD structured data (``application/ld+json``, including arrays and
   ``@graph``).
2. Open Graph / meta tags.
3. HTML selectors and labelled specification tables.

Values that are not present stay ``None`` — nothing is guessed or invented.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.sitemap import normalize_listing_url, source_id_from_url

log = logging.getLogger("dubicars.parse")

# ---------------------------------------------------------------------------
# Regular expressions / constants
# ---------------------------------------------------------------------------
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")
_PRICE_RE = re.compile(r"(\d[\d,\s]*(?:\.\d+)?)")
_NUMBER_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
_MILEAGE_TEXT_RE = re.compile(
    r"([\d.,\s]+)\s*(km|kms|kilometers?|kilometres?|mi|miles)\b", re.IGNORECASE
)
_CYLINDERS_RE = re.compile(r"(\d{1,2})\s*(?:cylinders?|cyl)\b", re.IGNORECASE)
_HP_RE = re.compile(r"(\d{2,4})\s*(?:hp|bhp|horsepower|ps)\b", re.IGNORECASE)

_TITLE_SUFFIX_RE = re.compile(r"\s*[|\-–]\s*dubicars(?:\.com)?\s*$", re.IGNORECASE)

_IMAGE_ATTRS = (
    "data-src",
    "data-original",
    "data-lazy-src",
    "data-lazy",
    "data-image",
    "data-full",
    "data-large",
    "data-zoom-image",
    "data-bg",
    "src",
)
_SRCSET_ATTRS = ("data-srcset", "srcset")
_JUNK_IMAGE_RE = re.compile(
    r"(logo|favicon|sprite|placeholder|spinner|avatar|watermark|"
    r"app-?icon|google-?play|badge|mcusercontent|/flags?/|/icons?/|/img/|/specs/|"
    r"flag[-_]|/icon[-_]|loading[-_.]?(?:gif|svg|png)|blank\.(?:gif|png|svg))",
    re.IGNORECASE,
)
_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|avif|gif)(?:$|\?)", re.IGNORECASE)
_NON_PHOTO_EXT_RE = re.compile(r"\.(?:svg|gif)(?:$|\?)", re.IGNORECASE)

# Containers that hold *this* listing's photo gallery (not "similar cars" sliders).
_GALLERY_SELECTORS = (
    "li[class*=carImageItem] img",
    "[class*=carImageItem] img",
    "[class*=gallery] img",
    "[data-gallery] img",
)

# The current hero photo: a large, eagerly loaded cover image of this listing.
_HERO_SELECTORS = (
    'img[fetchpriority="high"]',
    'img[loading="eager"]',
    'img[class*="object-fit-cover"]',
)

# The same photo is served at several widths (/w_1300x760/).
_IMAGE_WIDTH_RE = re.compile(r"/w_(\d+)x(\d+)/", re.IGNORECASE)

# ``<i class="ds-icon icon--dirham" aria-label="AED"></i> 65,500``
_CURRENCY_LABELS = {
    "aed": "AED",
    "usd": "USD",
    "sar": "SAR",
    "dirham": "AED",
    "dollar": "USD",
    "riyal": "SAR",
    "dhs": "AED",
}

_OG_IMAGE_KEYS = (
    "og:image",
    "og:image:secure_url",
    "og:image:url",
    "twitter:image",
    "twitter:image:src",
)

_AVAILABILITY_MAP = {
    "instock": "available",
    "limitedavailability": "available",
    "onlineonly": "available",
    "soldout": "sold",
    "outofstock": "unavailable",
    "discontinued": "unavailable",
    "preorder": "preorder",
    "presale": "preorder",
}

# Spec labels we accept (normalised) mapped to the record field they feed.
_FIELD_LABELS: dict[str, tuple[str, ...]] = {
    "make": ("make", "brand", "manufacturer", "car_make"),
    "model": ("model", "car_model", "trim", "sub_model", "series"),
    "year": ("year", "model_year", "manufacturing_year", "make_year"),
    "price": ("price", "asking_price", "sale_price"),
    "mileage_km": ("mileage", "kilometers", "kilometres", "km", "odometer", "mileage_km"),
    "transmission": ("transmission", "gearbox", "gear_type", "transmission_type"),
    "fuel_type": ("fuel", "fuel_type", "fueltype"),
    "body_type": ("body", "body_type", "body_style", "bodytype"),
    "exterior_color": ("exterior_color", "exterior_colour", "color", "colour", "exterior"),
    "interior_color": ("interior_color", "interior_colour", "interior"),
    "engine_capacity": (
        "engine_capacity",
        "engine_size",
        "engine",
        "displacement",
        "engine_displacement",
        "engine_cc",
    ),
    "cylinders": ("cylinders", "no_of_cylinders", "number_of_cylinders", "cylinder"),
    "horsepower": ("horsepower", "power", "hp", "bhp", "engine_power"),
    "location": ("location", "city", "emirate", "area", "region", "listed_in"),
    "dealer_name": ("dealer", "dealer_name", "seller", "seller_name", "showroom"),
    "condition": ("condition", "vehicle_condition"),
}

_KNOWN_SPEC_KEYS = {alias for aliases in _FIELD_LABELS.values() for alias in aliases} | {
    "regional_specs",
    "regional_spec",
    "warranty",
    "doors",
    "no_of_doors",
    "seats",
    "no_of_seats",
    "drive_type",
    "steering_side",
    "target_market",
    "registered_in",
    "plate",
    "vin",
    "chassis_number",
    "torque",
    "top_speed",
    "acceleration",
    "fuel_economy",
    "service_history",
    "no_of_owners",
    "vehicle_type",
    "category",
    "trim",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return len(value) == 0
    return False


def _pick(*values: Any) -> Any:
    for value in values:
        if not _is_blank(value):
            return value
    return None


def lookup(dictionary: dict | None, keys: Iterable[str]) -> Any:
    if not dictionary:
        return None
    for key in keys:
        if key in dictionary and not _is_blank(dictionary[key]):
            return dictionary[key]
    return None


def normalize_spec_key(label: str | None) -> str | None:
    if not label:
        return None
    key = label.strip().lower().rstrip(":").strip()
    key = key.replace("&", " and ")
    key = re.sub(r"[^a-z0-9]+", "_", key).strip("_")
    return key or None


# ---------------------------------------------------------------------------
# Number / date parsing
# ---------------------------------------------------------------------------
def parse_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    match = _NUMBER_RE.search(str(value))
    if not match:
        return None
    raw = match.group(1).replace(",", "").replace(" ", "")
    try:
        return int(float(raw))
    except ValueError:
        return None


def parse_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = _PRICE_RE.search(str(value))
    if not match:
        return None
    raw = match.group(1).replace(",", "").replace(" ", "")
    try:
        return float(raw)
    except ValueError:
        return None


def parse_year(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and 1880 <= value <= 2100:
        return value
    match = _YEAR_RE.search(str(value).strip())
    if not match:
        return None
    year = int(match.group(1))
    return year if 1880 <= year <= 2100 else None


def parse_mileage_km(value: Any) -> int | None:
    """Mileage in kilometres, converting miles when the unit is explicit."""
    if value is None:
        return None
    if isinstance(value, dict):
        unit = str(value.get("unitCode") or value.get("unitText") or "").upper()
        amount = value.get("value")
        parsed = parse_int(amount)
        if parsed is None:
            return parse_mileage_km(amount)
        if unit in ("SMI", "MI", "MILE", "MILES"):
            return int(round(parsed * 1.609344))
        return parsed
    text = str(value)
    parsed = parse_int(text)
    if parsed is None:
        return None
    if re.search(r"\b(mi|mile|miles)\b", text, re.IGNORECASE):
        return int(round(parsed * 1.609344))
    return parsed


def parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d %b %Y", "%d/%m/%Y", "%B %d, %Y"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# JSON-LD
# ---------------------------------------------------------------------------
def _flatten_jsonld(obj: Any) -> Iterable[dict]:
    if isinstance(obj, list):
        for item in obj:
            yield from _flatten_jsonld(item)
    elif isinstance(obj, dict):
        yield obj
        for key in ("@graph", "mainEntity", "itemListElement", "hasPart"):
            if key in obj:
                yield from _flatten_jsonld(obj[key])


def extract_jsonld_nodes(soup: BeautifulSoup) -> list[dict]:
    nodes: list[dict] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string if script.string is not None else script.get_text()
        if not raw or not raw.strip():
            continue
        payload: Any = None
        for candidate in (raw, raw.strip().rstrip(";"), _strip_js_wrapper(raw)):
            if not candidate:
                continue
            try:
                payload = json.loads(candidate)
                break
            except (json.JSONDecodeError, TypeError):
                continue
        if payload is None:
            log.debug("skipping unparsable JSON-LD block")
            continue
        nodes.extend(_flatten_jsonld(payload))
    return nodes


def _strip_js_wrapper(raw: str) -> str | None:
    """Handle blocks wrapped like ``window.__DATA__ = {...};``."""
    text = raw.strip()
    if "{" not in text or "}" not in text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if end <= start:
        return None
    return text[start : end + 1]


def _node_types(node: dict) -> set[str]:
    raw = node.get("@type")
    values = raw if isinstance(raw, list) else [raw]
    types = set()
    for value in values:
        if isinstance(value, str):
            types.add(value.rsplit("/", 1)[-1].lower())
    return types


def pick_vehicle_node(nodes: list[dict]) -> dict:
    priority = {"vehicle": 5, "car": 5, "vehiclemodel": 4, "product": 3}
    best: tuple[int, int, dict] | None = None
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        types = _node_types(node)
        score = max((priority.get(t, 0) for t in types), default=0)
        if score == 0:
            continue
        bonus = 1 if (_offers(node) or node.get("image") or node.get("name")) else 0
        candidate = (score, bonus, -index, node)
        if best is None or candidate[:3] > best[:3]:
            best = candidate
    return best[3] if best else {}


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    return {}


def _first_offer(node: dict) -> dict:
    return _as_dict(node.get("offers"))


def _offers(node: dict) -> dict:
    return _first_offer(node)


def _name_of(value: Any) -> str | None:
    if isinstance(value, dict):
        return clean_text(_pick(value.get("name"), value.get("legalName"), value.get("title")))
    if isinstance(value, list):
        for item in value:
            name = _name_of(item)
            if name:
                return name
        return None
    return clean_text(value)


# ---------------------------------------------------------------------------
# Spec tables
# ---------------------------------------------------------------------------
def extract_specs(soup: BeautifulSoup) -> dict[str, str]:
    specs: dict[str, str] = {}

    def add(label: str | None, value: str | None) -> None:
        key = normalize_spec_key(label)
        if not key or key in specs:
            return
        if key not in _KNOWN_SPEC_KEYS:
            return
        cleaned = clean_text(value)
        if not cleaned or len(cleaned) > 120:
            return
        if len(label or "") > 40:
            return
        specs[key] = cleaned

    for dl in soup.find_all("dl"):
        for term in dl.find_all("dt"):
            definition = term.find_next_sibling("dd")
            if definition is not None:
                add(term.get_text(" ", strip=True), definition.get_text(" ", strip=True))

    for row in soup.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False) or row.find_all(["th", "td"])
        if len(cells) == 2:
            add(cells[0].get_text(" ", strip=True), cells[1].get_text(" ", strip=True))

    containers = soup.select(
        "[class*=spec], [class*=detail], [class*=overview], [class*=feature], "
        "[class*=attribute], [class*=info], [id*=spec]"
    )
    for container in containers:
        for item in container.find_all(["li", "div", "span", "p"], recursive=True):
            # Icons and other text-less nodes must not hide the label, so only
            # text-bearing children are considered:
            #   <li><img/><span><span>Model year</span><a>2025</a></span></li>
            children = [
                child
                for child in item.find_all(recursive=False)
                if child.name and clean_text(child.get_text(" ", strip=True))
            ]
            if len(children) < 2:
                continue
            label = children[0].get_text(" ", strip=True)
            value = " ".join(child.get_text(" ", strip=True) for child in children[1:])
            add(label, value)

    return specs


def spec_value(specs: dict[str, str], field_name: str) -> str | None:
    for alias in _FIELD_LABELS.get(field_name, ()):
        if specs.get(alias):
            return specs[alias]
    return None


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------
def _srcset_candidates(value: str) -> list[str]:
    """Return srcset URLs ordered by their width/scale descriptor."""
    scored: list[tuple[float, str]] = []
    for part in value.split(","):
        piece = part.strip()
        if not piece:
            continue
        bits = piece.split()
        url = bits[0]
        score = 0.0
        if len(bits) > 1:
            descriptor = bits[1].lower()
            try:
                if descriptor.endswith("w"):
                    score = float(descriptor[:-1])
                elif descriptor.endswith("x"):
                    score = float(descriptor[:-1]) * 1000
            except ValueError:
                score = 0.0
        scored.append((score, url))
    return [url for _, url in sorted(scored, key=lambda item: item[0], reverse=True)]


def _absolute_image(url: str | None, base_url: str) -> str | None:
    if not url:
        return None
    value = str(url).strip().strip('"').strip("'")
    if not value or value.startswith(("data:", "blob:", "javascript:", "#")):
        return None
    if value.startswith("//"):
        value = "https:" + value
    value = urljoin(base_url, value)
    if not value.startswith(("http://", "https://")):
        return None
    if _JUNK_IMAGE_RE.search(value) or _NON_PHOTO_EXT_RE.search(value.split("?", 1)[0]):
        return None
    return value


def _jsonld_images(value: Any) -> list[str]:
    urls: list[str] = []
    if value is None:
        return urls
    if isinstance(value, str):
        urls.append(value)
    elif isinstance(value, (list, tuple)):
        for item in value:
            urls.extend(_jsonld_images(item))
    elif isinstance(value, dict):
        for key in ("url", "contentUrl", "thumbnailUrl", "@id", "src"):
            if value.get(key):
                urls.extend(_jsonld_images(value[key]))
    return urls


def _tag_image_values(img) -> list[str]:
    values: list[str] = []
    for attr in _IMAGE_ATTRS:
        raw = img.get(attr)
        if attr in _SRCSET_ATTRS:
            continue
        if raw:
            values.append(raw)
            break
    for attr in _SRCSET_ATTRS:
        raw = img.get(attr)
        if raw:
            # Keep the largest version of each image, not every scale.
            best = _srcset_candidates(raw)
            if best:
                values.append(best[0])
            break
    return values


def _image_width(url: str) -> int:
    """Width encoded in a DubiCars image path (``/w_1300x760/``), 0 if absent."""
    match = _IMAGE_WIDTH_RE.search(url)
    if not match:
        return 0
    try:
        return int(match.group(1))
    except ValueError:
        return 0


def extract_image_urls(
    soup: BeautifulSoup,
    base_url: str,
    jsonld_images: Any = (),
) -> list[str]:
    candidates: list[str] = []

    # The hero photo of the current listing is the most valuable image, so it
    # is collected first even when the gallery markup changes.
    hero: list[str] = []
    seen_hero: set[int] = set()
    for selector in _HERO_SELECTORS:
        for img in soup.select(selector):
            if id(img) in seen_hero:
                continue
            seen_hero.add(id(img))
            hero.extend(_tag_image_values(img))
    candidates.extend(hero)

    # Prefer the listing's own gallery; only fall back to every <img> when the
    # page does not expose one (that fallback includes site chrome).
    gallery: list[str] = []
    seen_tags: set[int] = set()
    for selector in _GALLERY_SELECTORS:
        for img in soup.select(selector):
            if id(img) in seen_tags:
                continue
            seen_tags.add(id(img))
            gallery.extend(_tag_image_values(img))

    if gallery:
        candidates.extend(gallery)
    else:
        for img in soup.find_all("img"):
            if img.find_parent(["header", "nav", "footer"]) is not None:
                continue
            candidates.extend(_tag_image_values(img))

        for node in soup.select("[style*=background-image], [data-background], [data-bg]"):
            raw = node.get("data-background") or node.get("data-bg")
            if raw:
                candidates.append(raw)
            style = node.get("style") or ""
            for match in re.finditer(r"url\((.*?)\)", style):
                candidates.append(match.group(1).strip("'\" "))

        for link in soup.select('link[rel="preload"][as="image"], link[rel="image_src"]'):
            if link.get("href"):
                candidates.append(link["href"])

    candidates.extend(_jsonld_images(jsonld_images))

    for node in soup.select(
        'meta[property="og:image"], meta[property="og:image:secure_url"], '
        'meta[property="og:image:url"], meta[name="twitter:image"], '
        'meta[name="twitter:image:src"]'
    ):
        content = node.get("content")
        if content:
            candidates.append(content)

    urls: list[str] = []
    position: dict[str, int] = {}
    for candidate in candidates:
        absolute = _absolute_image(candidate, base_url)
        if not absolute:
            continue
        # The same photo is offered at several widths; keep the largest.
        filename = absolute.split("#", 1)[0].rsplit("/", 1)[-1].split("?", 1)[0].lower()
        if not filename:
            continue
        clean_url = absolute.split("#", 1)[0]
        index = position.get(filename)
        if index is None:
            position[filename] = len(urls)
            urls.append(clean_url)
        elif _image_width(clean_url) > _image_width(urls[index]):
            urls[index] = clean_url
    return urls


# ---------------------------------------------------------------------------
# Meta / DOM helpers
# ---------------------------------------------------------------------------
def open_graph(soup: BeautifulSoup) -> dict[str, str]:
    data: dict[str, str] = {}
    for node in soup.find_all("meta"):
        key = node.get("property") or node.get("name") or node.get("itemprop")
        content = node.get("content")
        if key and content and key not in data:
            data[key.strip().lower()] = clean_text(content) or ""
    return {key: value for key, value in data.items() if value}


def _page_title(soup: BeautifulSoup, og: dict[str, str]) -> str | None:
    heading = soup.find("h1")
    candidates = [
        og.get("og:title"),
        og.get("twitter:title"),
        heading.get_text(" ", strip=True) if heading else None,
        soup.title.get_text(strip=True) if soup.title else None,
    ]
    for candidate in candidates:
        cleaned = clean_text(candidate)
        if not cleaned:
            continue
        if candidate is not og.get("og:title"):
            cleaned = _TITLE_SUFFIX_RE.sub("", cleaned).strip() or cleaned
        return cleaned
    return None


def _meta_description(soup: BeautifulSoup, og: dict[str, str]) -> str | None:
    meta = soup.select_one('meta[name="description"], meta[property="og:description"]')
    return clean_text(
        _pick(og.get("og:description"), meta.get("content") if meta else None)
    )


def _status_from_badges(soup: BeautifulSoup) -> str | None:
    selectors = (
        "[class*=status], [class*=badge], [class*=label-sold], [data-status], [itemprop=availability]"
    )
    mapping = {
        "sold out": "sold",
        "sold": "sold",
        "reserved": "reserved",
        "unavailable": "unavailable",
    }
    for node in soup.select(selectors):
        text = clean_text(node.get_text(" ", strip=True))
        if not text or len(text) > 40:
            continue
        lowered = text.lower()
        for needle, status in mapping.items():
            if lowered == needle or lowered.startswith(needle):
                return status
    return None


def _status_from_availability(value: Any) -> str | None:
    if value is None:
        return None
    raw = value
    if isinstance(value, dict):
        raw = value.get("name") or value.get("url") or value.get("value")
    if isinstance(value, list):
        for item in value:
            status = _status_from_availability(item)
            if status:
                return status
        return None
    text = str(raw or "").strip().lower().rsplit("/", 1)[-1]
    return _AVAILABILITY_MAP.get(text)


def _dom_price(soup: BeautifulSoup) -> tuple[float | None, str | None]:
    """Read the price block that carries a currency icon.

    ``<div><i class="icon--dirham" aria-label="AED"></i> 65,500</div>``
    """
    icons = soup.select("main i[aria-label], main i[data-currency]")
    if not icons:
        icons = soup.select("i[aria-label], i[data-currency]")
    for icon in icons:
        currency = _CURRENCY_LABELS.get(
            normalize_spec_key(icon.get("aria-label") or icon.get("data-currency")) or ""
        )
        if not currency:
            continue
        container = icon.parent
        if container is None:
            continue
        amount = parse_float(clean_text(container.get_text(" ", strip=True)) or "")
        if amount:
            return amount, currency
    return None, None


def _dealer_block(node: dict) -> dict:
    offers = _first_offer(node)
    seller = _pick(
        offers.get("seller") if isinstance(offers, dict) else None,
        node.get("seller"),
        node.get("author"),
        node.get("provider"),
        node.get("sourceOrganization"),
    )
    seller_dict = _as_dict(seller)
    info: dict[str, Any] = {}
    name = _name_of(seller) if not isinstance(seller, str) else clean_text(seller)
    if name:
        info["name"] = name
    phone = clean_text(
        seller_dict.get("telephone")
        or seller_dict.get("phone")
        or _as_dict(seller_dict.get("contactPoint")).get("telephone")
    )
    if phone:
        info["phone"] = phone
    url = clean_text(seller_dict.get("url") or seller_dict.get("@id"))
    if url and url.startswith(("http://", "https://")):
        info["url"] = url.split("#", 1)[0]
    address = seller_dict.get("address")
    address_text = _location_text(address)
    if address_text:
        info["address"] = address_text
    return info


def _location_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        locality = clean_text(value.get("addressLocality"))
        if locality:
            return locality
        for key in ("address", "areaServed", "location", "containedInPlace"):
            if value.get(key):
                nested = _location_text(value[key])
                if nested:
                    return nested
        region = clean_text(value.get("addressRegion"))
        country = clean_text(value.get("addressCountry"))
        parts = [part for part in (region, country) if part]
        return ", ".join(parts) if parts else _name_of(value)
    if isinstance(value, list):
        for item in value:
            text = _location_text(item)
            if text:
                return text
    return None


_POSTED_BY_RE = re.compile(r"^(?:posted by|sold by|seller\s*:)\s*", re.IGNORECASE)


def _dom_dealer(soup: BeautifulSoup) -> dict:
    info: dict[str, str] = {}
    selectors = (
        ".seller-intro",
        "[class*=seller-intro]",
        "[class*=dealer-name]",
        "[class*=seller-name]",
        "[class*=dealer] h1",
        "[class*=dealer] h2",
        "[class*=dealer] h3",
        "[class*=seller] h2",
        "[class*=seller] h3",
        '[itemprop="seller"] [itemprop="name"]',
        "[data-dealer-name]",
    )
    for selector in selectors:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = clean_text(node.get_text(" ", strip=True))
        if not text:
            continue
        text = _POSTED_BY_RE.sub("", text).strip()
        if text and len(text) <= 120:
            info["name"] = text
            break
    phone_node = soup.select_one('[itemprop="telephone"], [class*=dealer] a[href^="tel:"]')
    if phone_node is not None:
        raw = phone_node.get("content") or phone_node.get("href") or phone_node.get_text(" ", strip=True)
        cleaned = clean_text(str(raw).replace("tel:", ""))
        if cleaned and len(cleaned) <= 40:
            info["phone"] = cleaned
    return info


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def parse_listing(html: str, url: str) -> dict:
    """Extract every reliably available public field from a listing page."""
    soup = BeautifulSoup(html or "", "html.parser")
    canonical_url = normalize_listing_url(url) or url
    nodes = extract_jsonld_nodes(soup)
    vehicle = pick_vehicle_node(nodes)
    offers = _first_offer(vehicle)
    og = open_graph(soup)
    specs = extract_specs(soup)

    for prop in vehicle.get("additionalProperty") or []:
        if isinstance(prop, dict):
            label = normalize_spec_key(prop.get("name"))
            value = clean_text(prop.get("value"))
            if label and value and label in _KNOWN_SPEC_KEYS and label not in specs:
                specs[label] = value

    # Structured data that the spec table may not repeat.
    for json_key, spec_key in (
        ("color", "exterior_color"),
        ("vehicleInteriorColor", "interior_color"),
        ("numberOfDoors", "doors"),
        ("seatingCapacity", "seats"),
        ("vehicleColor", "exterior_color"),
    ):
        value = clean_text(vehicle.get(json_key))
        if value and spec_key in _KNOWN_SPEC_KEYS:
            specs.setdefault(spec_key, value)

    title = clean_text(_pick(vehicle.get("name"), _page_title(soup, og)))
    if title:
        title = _TITLE_SUFFIX_RE.sub("", title).strip() or title

    price_raw = _pick(
        offers.get("price"),
        offers.get("lowPrice"),
        _as_dict(offers.get("priceSpecification")).get("price"),
        og.get("product:price:amount"),
        og.get("og:price:amount"),
        og.get("price"),
        spec_value(specs, "price"),
    )
    price = parse_float(price_raw)
    if price is None:
        price_node = soup.select_one('[itemprop="price"]')
        if price_node is not None:
            price = parse_float(price_node.get("content") or price_node.get_text(" ", strip=True))

    currency = clean_text(
        _pick(
            offers.get("priceCurrency"),
            _as_dict(offers.get("priceSpecification")).get("priceCurrency"),
            og.get("product:price:currency"),
            og.get("og:price:currency"),
        )
    )
    if currency:
        currency = currency.upper()[:8]
    else:
        # Fall back to the visible price block when the structured data does not
        # state the currency (DubiCars renders it as a currency icon).
        dom_price, dom_currency = _dom_price(soup)
        if price is None:
            price = dom_price
        if dom_currency:
            currency = dom_currency[:8]
    # No currency is invented: the site can display USD, AED or SAR depending
    # on the visitor's selection, and only the page can tell us which.

    mileage_value = _pick(
        vehicle.get("mileageFromOdometer"),
        vehicle.get("vehicleOdometer"),
    )
    mileage = parse_mileage_km(mileage_value)
    if mileage is None:
        mileage = parse_mileage_km(spec_value(specs, "mileage_km"))
    if mileage is None:
        body_text = soup.get_text(" ", strip=True)
        match = _MILEAGE_TEXT_RE.search(body_text)
        if match:
            mileage = parse_mileage_km(match.group(0))

    year = parse_year(_pick(vehicle.get("vehicleModelDate"), vehicle.get("modelDate")))
    if year is None:
        year = parse_year(spec_value(specs, "year"))
    if year is None and title:
        year = parse_year(title)

    engine_node = _as_dict(vehicle.get("vehicleEngine"))
    engine_capacity = clean_text(
        _pick(
            engine_node.get("engineDisplacement"),
            vehicle.get("engineDisplacement"),
            spec_value(specs, "engine_capacity"),
        )
    )
    if not engine_capacity:
        capacity_node = soup.select_one("[itemprop=engineDisplacement]")
        engine_capacity = clean_text(capacity_node.get_text(" ", strip=True)) if capacity_node else None

    cylinders = parse_int(
        _pick(
            engine_node.get("engineCylinders"),
            engine_node.get("numberOfCylinders"),
            vehicle.get("numberOfCylinders"),
            spec_value(specs, "cylinders"),
        )
    )
    if cylinders is None:
        capacity_text = " ".join(filter(None, [engine_capacity, str(mileage or "")]))
        match = _CYLINDERS_RE.search(capacity_text)
        if match:
            cylinders = int(match.group(1))

    power_node = engine_node.get("enginePower")
    horsepower_raw = _pick(
        power_node.get("value") if isinstance(power_node, dict) else power_node,
        engine_node.get("enginePower"),
        spec_value(specs, "horsepower"),
    )
    horsepower = parse_int(horsepower_raw)
    if horsepower is None:
        match = _HP_RE.search(soup.get_text(" ", strip=True))
        if match:
            horsepower = int(match.group(1))

    description = clean_text(_pick(vehicle.get("description"), _meta_description(soup, og)))
    if not description:
        node = soup.select_one('[itemprop="description"], [class*=description]')
        description = clean_text(node.get_text(" ", strip=True)) if node else None
    if description and len(description) > 8000:
        description = description[:8000]

    location = _pick(
        _location_text(offers.get("availableAtOrFrom")),
        _location_text(vehicle.get("areaServed")),
        _location_text(vehicle.get("address")),
        _location_text(_as_dict(offers.get("seller")).get("address")),
        spec_value(specs, "location"),
    )

    dealer_info = _dealer_block(vehicle)
    dom_dealer = _dom_dealer(soup)
    for key, value in dom_dealer.items():
        dealer_info.setdefault(key, value)
    if not dealer_info.get("name"):
        dealer_info.pop("name", None)
    if not dealer_info:
        dealer_info = {}

    published_at = parse_datetime(
        _pick(
            vehicle.get("datePosted"),
            vehicle.get("datePublished"),
            offers.get("validFrom"),
            og.get("article:published_time"),
            og.get("article:modified_time"),
        )
    )
    if published_at is None:
        time_node = soup.select_one("time[datetime]")
        if time_node is not None:
            published_at = parse_datetime(time_node.get("datetime"))

    availability = _pick(
        offers.get("availability"),
        vehicle.get("availability"),
    )
    listing_status = _status_from_availability(availability)
    if listing_status is None:
        listing_status = _status_from_badges(soup)

    make = _pick(
        _name_of(vehicle.get("brand")),
        _name_of(vehicle.get("manufacturer")),
        spec_value(specs, "make"),
        og.get("product:brand"),
    )
    model = _pick(
        _name_of(vehicle.get("model")),
        spec_value(specs, "model"),
    )

    transmission = _pick(
        _name_of(vehicle.get("vehicleTransmission")),
        spec_value(specs, "transmission"),
    )
    fuel_type = _pick(
        _name_of(vehicle.get("fuelType")),
        spec_value(specs, "fuel_type"),
    )
    body_type = _pick(
        _name_of(vehicle.get("bodyType")),
        spec_value(specs, "body_type"),
    )
    exterior_color = _pick(
        _name_of(vehicle.get("vehicleColor")),
        _name_of(vehicle.get("color")),
        spec_value(specs, "exterior_color"),
    )
    interior_color = _pick(
        _name_of(vehicle.get("vehicleInteriorColor")),
        spec_value(specs, "interior_color"),
    )

    jsonld_images = _jsonld_images(vehicle.get("image"))
    images = extract_image_urls(soup, url, jsonld_images=jsonld_images)

    source_id = clean_text(_pick(vehicle.get("sku"), vehicle.get("productID")))
    if not source_id:
        source_id = source_id_from_url(canonical_url)

    raw_data = {
        "jsonld": nodes[:25],
        "specs": specs,
        "og": og,
    }

    return {
        "listing_url": canonical_url,
        "source_id": source_id,
        "title": title,
        "make": clean_text(make),
        "model": clean_text(model),
        "year": year,
        "price": price,
        "currency": currency,
        "mileage_km": mileage,
        "transmission": clean_text(transmission),
        "fuel_type": clean_text(fuel_type),
        "body_type": clean_text(body_type),
        "exterior_color": clean_text(exterior_color),
        "interior_color": clean_text(interior_color),
        "engine_capacity": engine_capacity,
        "cylinders": cylinders,
        "horsepower": horsepower,
        "specifications": specs or None,
        "description": description,
        "location": clean_text(location),
        "dealer_name": clean_text(dealer_info.get("name")),
        "dealer_phone": clean_text(dealer_info.get("phone")),
        "dealer_info": dealer_info or None,
        "image_urls": images,
        "published_at": published_at,
        "listing_status": listing_status,
        "raw_data": raw_data,
    }
