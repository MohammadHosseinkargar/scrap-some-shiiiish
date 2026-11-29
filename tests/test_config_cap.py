"""The authorized 5-runs/hour ceiling cannot be raised from .env."""

from __future__ import annotations

from app.config import AUTHORIZED_MAX_RUNS_PER_HOUR, Settings


def test_configured_run_limit_is_capped_and_remembered():
    settings = Settings(_env_file=None, max_runs_per_hour=10000)

    assert AUTHORIZED_MAX_RUNS_PER_HOUR == 5
    assert settings.max_runs_per_hour == 5
    # kept so the CLI can say the value was capped instead of ignoring it silently
    assert settings.max_runs_per_hour_requested == 10000


def test_default_limit_is_the_authorized_ceiling():
    settings = Settings(_env_file=None)

    assert settings.max_runs_per_hour == 5
    assert settings.max_runs_per_hour_requested is None


def test_lower_limit_is_allowed():
    settings = Settings(_env_file=None, max_runs_per_hour=2)

    assert settings.max_runs_per_hour == 2
    assert settings.max_runs_per_hour_requested == 2
