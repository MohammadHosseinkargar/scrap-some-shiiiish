"""Application settings loaded from environment / .env file.

Only non-secret defaults live here. Credentials always come from ``.env``.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"

# Written authorization from DubiCars: at most 5 complete scraping runs per hour.
AUTHORIZED_MAX_RUNS_PER_HOUR = 5
RATE_LIMIT_WINDOW_MINUTES = 60


class Settings(BaseSettings):
    # --- database -------------------------------------------------------
    database_url: str = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/dubicars"
    )

    # --- source ---------------------------------------------------------
    sitemap_index_url: str = "https://www.dubicars.com/sitemap.xml"
    # Comma separated substrings used to pick relevant sitemap files from the index.
    sitemap_include_patterns: str = "car-listings,used-cars"
    # Comma separated substrings used to drop irrelevant sitemap files.
    sitemap_exclude_patterns: str = "-ar-,dealers,new-cars,general"

    # --- batching -------------------------------------------------------
    # Listings are fetched in pages of this size and committed as one DB batch.
    batch_size: int = 10

    # --- run limits -----------------------------------------------------
    # Authorized ceiling: 5 complete runs per rolling hour. Never higher.
    max_runs_per_hour: int = AUTHORIZED_MAX_RUNS_PER_HOUR
    # The run cap limits how many runs may *start* per hour, not how many listings
    # a run may read. One long run therefore already reaches ~900-1000
    # listings/hour at a 4 second page delay (1000 pages x 4s = 67 minutes).
    max_listings_per_run: int = 1000

    # --- browser --------------------------------------------------------
    request_delay_seconds: float = 4.0
    page_timeout_ms: int = 45000
    headless: bool = True
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 "
        "GaarazhBot/1.0 (+https://gaarazh.ir)"
    )
    # Extra wait for JS rendered listings once the DOM is ready.
    jsonld_wait_ms: int = 8000

    # --- reliability ----------------------------------------------------
    resume_enabled: bool = True
    # A "running" record without a heartbeat for this long is considered dead.
    stale_run_minutes: int = 15

    # --- logging --------------------------------------------------------
    log_level: str = "INFO"
    log_file: str = "scraper.log"

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        value = value.strip()
        if value.startswith("postgres://"):
            value = "postgresql+psycopg://" + value[len("postgres://"):]
        elif value.startswith("postgresql://") and "+" not in value.split("://", 1)[0]:
            value = "postgresql+psycopg://" + value[len("postgresql://"):]
        return value

    @field_validator("max_runs_per_hour")
    @classmethod
    def _cap_run_limit(cls, value: int) -> int:
        """Never allow more than the authorized 5 runs/hour."""
        if value < 1:
            return 1
        if value > AUTHORIZED_MAX_RUNS_PER_HOUR:
            return AUTHORIZED_MAX_RUNS_PER_HOUR
        return value

    @field_validator("max_listings_per_run")
    @classmethod
    def _min_one_listing(cls, value: int) -> int:
        return max(1, value)

    @field_validator("batch_size")
    @classmethod
    def _min_one_batch(cls, value: int) -> int:
        return max(1, value)

    @field_validator("request_delay_seconds")
    @classmethod
    def _min_delay(cls, value: float) -> float:
        return max(0.0, float(value))

    @field_validator("log_level")
    @classmethod
    def _upper_level(cls, value: str) -> str:
        return (value or "INFO").strip().upper()

    @property
    def sitemap_includes(self) -> list[str]:
        return _split(self.sitemap_include_patterns)

    @property
    def sitemap_excludes(self) -> list[str]:
        return _split(self.sitemap_exclude_patterns)

    @property
    def listing_throughput_per_hour(self) -> int:
        """Upper bound of listings per hour: one page load per request delay."""
        delay = max(float(self.request_delay_seconds), 0.5)
        return int(3600 / delay)

    def masked_database_url(self) -> str:
        """Database URL safe for logs (password removed)."""
        url = self.database_url
        prefix, _, rest = url.partition("://")
        if not rest:
            return prefix
        credentials, _, host = rest.rpartition("@")
        if not credentials:
            return f"{prefix}://{rest}"
        user = credentials.split(":", 1)[0]
        return f"{prefix}://{user}:***@{host}"


def _split(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


settings = Settings()
