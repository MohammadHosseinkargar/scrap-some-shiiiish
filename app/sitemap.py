"""Dynamic sitemap discovery and listing-URL validation.

The sitemap index is read at runtime, relevant child sitemaps are selected by
name, and only URLs that look like a single used-car detail page on the
authorized host are accepted. No ``/search`` page or category pagination is
required.
"""

from __future__ import annotations

import gzip
import logging
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit

log = logging.getLogger("dubicars.sitemap")

# Only these hosts are part of the authorized scope.
AUTHORIZED_HOSTS = ("www.dubicars.com", "dubicars.com")

# Authorized used-car listing detail pages look like:
#   https://www.dubicars.com/2004-ferrari-456-m-gta-61888.html
LISTING_PATH_RE = re.compile(r"^/[a-z0-9][a-z0-9._\-]*-(\d{1,12})\.html$", re.IGNORECASE)

MAX_SITEMAP_FILES = 20
MAX_NESTED_DEPTH = 2


class SitemapError(RuntimeError):
    """Sitemap could not be read or parsed."""


class AccessDenied(SitemapError):
    """Server refused access (401/403/429 or a bot challenge).

    We stop and report instead of attempting any bypass.
    """


@dataclass(frozen=True)
class SitemapEntry:
    loc: str
    lastmod: datetime | None = None
    source_id: str | None = None


@dataclass
class DiscoveryResult:
    listings: list[SitemapEntry] = field(default_factory=list)
    sitemap_files: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def urls(self) -> list[str]:
        return [entry.loc for entry in self.listings]


# ---------------------------------------------------------------------------
# URL normalisation / validation
# ---------------------------------------------------------------------------
def normalize_listing_url(url: str | None) -> str | None:
    """Return a canonical listing URL, or ``None`` when out of scope."""
    if not url:
        return None
    candidate = str(url).strip()
    if not candidate:
        return None
    parts = urlsplit(candidate)
    if parts.scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if host not in AUTHORIZED_HOSTS:
        return None
    path = parts.path or "/"
    if not LISTING_PATH_RE.match(path):
        return None
    return urlunsplit(("https", "www.dubicars.com", path, "", ""))


def is_listing_url(url: str | None) -> bool:
    return normalize_listing_url(url) is not None


def source_id_from_url(url: str | None) -> str | None:
    normalized = normalize_listing_url(url)
    if not normalized:
        return None
    match = LISTING_PATH_RE.match(urlsplit(normalized).path)
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# XML parsing
# ---------------------------------------------------------------------------
def parse_sitemap(xml_text: str) -> tuple[list[SitemapEntry], bool]:
    """Parse a sitemap document.

    Returns ``(entries, is_index)`` where ``entries`` are ``<url>`` or
    ``<sitemap>`` records depending on the document type.
    """
    text = (xml_text or "").strip()
    if not text:
        raise SitemapError("empty sitemap document")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SitemapError(f"invalid sitemap XML: {exc}") from exc

    tag = _localname(root.tag)
    is_index = tag == "sitemapindex"
    entries: list[SitemapEntry] = []

    for node in root:
        node_tag = _localname(node.tag)
        if is_index and node_tag != "sitemap":
            continue
        if not is_index and node_tag != "url":
            continue
        loc = None
        lastmod = None
        for child in node:
            child_tag = _localname(child.tag)
            if child_tag == "loc":
                loc = (child.text or "").strip()
            elif child_tag == "lastmod":
                lastmod = _parse_lastmod(child.text)
        if loc:
            entries.append(SitemapEntry(loc=loc, lastmod=lastmod))

    return entries, is_index


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if tag else ""


def _parse_lastmod(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip().replace("Z", "+00:00")
    for parser in (
        lambda v: datetime.fromisoformat(v),
        lambda v: datetime.strptime(v, "%Y-%m-%d"),
    ):
        try:
            parsed = parser(raw)
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def select_car_sitemaps(
    locations: Iterable[str],
    includes: Iterable[str],
    excludes: Iterable[str] = (),
) -> list[str]:
    """Pick relevant sitemap files from the index by name."""
    include_terms = [term.lower() for term in includes if term]
    exclude_terms = [term.lower() for term in excludes if term]
    selected: list[str] = []
    for loc in locations:
        lowered = loc.lower()
        if exclude_terms and any(term in lowered for term in exclude_terms):
            continue
        if include_terms and not any(term in lowered for term in include_terms):
            continue
        if loc not in selected:
            selected.append(loc)
    return selected


def extract_listing_entries(entries: Iterable[SitemapEntry]) -> list[SitemapEntry]:
    """Keep only in-scope listing detail URLs."""
    result: list[SitemapEntry] = []
    seen: set[str] = set()
    for entry in entries:
        normalized = normalize_listing_url(entry.loc)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(
            SitemapEntry(
                loc=normalized,
                lastmod=entry.lastmod,
                source_id=source_id_from_url(normalized),
            )
        )
    return result


def sort_listings(entries: Iterable[SitemapEntry]) -> list[SitemapEntry]:
    """Newest first: by ``lastmod`` when present, else by source id."""

    def key(entry: SitemapEntry) -> tuple[int, float, int]:
        has_lastmod = 1 if entry.lastmod else 0
        timestamp = entry.lastmod.timestamp() if entry.lastmod else 0.0
        sid = int(entry.source_id) if entry.source_id and entry.source_id.isdigit() else 0
        return (has_lastmod, timestamp, sid)

    return sorted(entries, key=key, reverse=True)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def fetch_sitemap(
    url: str,
    user_agent: str,
    timeout: float = 45.0,
) -> str:
    """Fetch a sitemap with a plain, honest HTTP request."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/xml,text/xml,application/xhtml+xml,*/*;q=0.8",
            "Accept-Encoding": "gzip",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            encoding = (response.headers.get("Content-Encoding") or "").lower()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            raise AccessDenied(
                f"{url} returned HTTP {exc.code}; access was refused. "
                "Stopping without attempting any bypass."
            ) from exc
        raise SitemapError(f"{url} returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SitemapError(f"cannot fetch {url}: {exc}") from exc

    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise SitemapError(f"cannot decompress {url}: {exc}") from exc
    return raw.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
def discover_listing_urls(
    index_url: str,
    *,
    user_agent: str,
    includes: Iterable[str] = ("car-listings", "used-cars"),
    excludes: Iterable[str] = ("-ar-", "dealers", "new-cars", "general"),
    timeout: float = 45.0,
    fetch: Callable[[str, str, float], str] | None = None,
) -> DiscoveryResult:
    """Read the sitemap index and collect authorized listing URLs."""
    fetcher = fetch or fetch_sitemap
    result = DiscoveryResult()
    collected: list[SitemapEntry] = []

    index_text = fetcher(index_url, user_agent, timeout)
    entries, is_index = parse_sitemap(index_text)
    log.info("sitemap index has %d entries (index=%s)", len(entries), is_index)

    if not is_index:
        collected.extend(extract_listing_entries(entries))
        result.sitemap_files.append(index_url)
    else:
        locations = [entry.loc for entry in entries]
        selected = select_car_sitemaps(locations, includes, excludes)
        if not selected:
            selected = [
                loc
                for loc in locations
                if not any(term in loc.lower() for term in excludes)
            ][:MAX_SITEMAP_FILES]
        selected = selected[:MAX_SITEMAP_FILES]
        log.info("selected %d sitemap file(s): %s", len(selected), ", ".join(selected))

        pending: list[tuple[str, int]] = [(loc, 1) for loc in selected]
        while pending:
            file_url, depth = pending.pop(0)
            if file_url in result.sitemap_files:
                continue
            try:
                text = fetcher(file_url, user_agent, timeout)
                child_entries, child_is_index = parse_sitemap(text)
            except AccessDenied:
                raise
            except SitemapError as exc:
                log.warning("skipping sitemap %s: %s", file_url, exc)
                result.failures.append(f"{file_url}: {exc}")
                continue

            result.sitemap_files.append(file_url)
            if child_is_index:
                if depth >= MAX_NESTED_DEPTH:
                    log.warning("nested sitemap depth limit reached at %s", file_url)
                    continue
                nested = select_car_sitemaps(
                    [entry.loc for entry in child_entries], includes, excludes
                )
                pending.extend((loc, depth + 1) for loc in nested[:MAX_SITEMAP_FILES])
                continue

            found = extract_listing_entries(child_entries)
            log.info("%s: %d listing URL(s) of %d entries", file_url, len(found), len(child_entries))
            collected.extend(found)

    result.listings = sort_listings(_dedupe(collected))
    log.info("discovered %d unique listing URL(s)", len(result.listings))
    return result


def _dedupe(entries: Iterable[SitemapEntry]) -> list[SitemapEntry]:
    seen: dict[str, SitemapEntry] = {}
    for entry in entries:
        existing = seen.get(entry.loc)
        if existing is None:
            seen[entry.loc] = entry
        elif entry.lastmod and (existing.lastmod is None or entry.lastmod > existing.lastmod):
            seen[entry.loc] = entry
    return list(seen.values())
