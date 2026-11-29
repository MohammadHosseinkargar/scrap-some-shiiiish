"""Logging configuration shared by the scraper CLI and helper scripts."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from app.config import PROJECT_ROOT, settings


def setup_logging(level: str | None = None) -> logging.Logger:
    log_level = (level or settings.log_level or "INFO").upper()
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(log_level)

    for handler in list(root.handlers):
        if getattr(handler, "_dubicars", False):
            root.removeHandler(handler)

    console = logging.StreamHandler(stream=sys.stdout)
    console.setFormatter(formatter)
    console._dubicars = True  # type: ignore[attr-defined]
    root.addHandler(console)

    log_path = Path(settings.log_file)
    if not log_path.is_absolute():
        log_path = PROJECT_ROOT / log_path
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler._dubicars = True  # type: ignore[attr-defined]
        root.addHandler(file_handler)
    except OSError as exc:  # pragma: no cover - depends on filesystem
        logging.getLogger("dubicars").warning("cannot write log file %s: %s", log_path, exc)

    return logging.getLogger("dubicars")
