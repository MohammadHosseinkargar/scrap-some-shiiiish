#!/usr/bin/env python3
"""صفر تا صد: راه‌اندازی و اجرای کامل با یک دستور.

    python start.py                # یک اجرای کامل (کوتاه‌ترین مسیر تا آگهی‌ها)
    python start.py --continuous   # اجراهای پشت سر هم تا وقتی متوقف شود
    python start.py --no-scrape    # فقط آماده‌سازی، بدون باز کردن مرورگر
    python start.py --docker       # اجبار مسیر Docker
    python start.py --local        # اجبار مسیر پایتون محلی
    python start.py --headed       # پنجره Chromium دیده شود (فقط مسیر محلی)

اسکریپت خودش تصمیم می‌گیرد Docker در دسترس است یا نه و همان مسیر را می‌رود.
هر مرحله را با درصد نشان می‌دهد و کد خروج اسکرپر را برمی‌گرداند:
0 = بدون خطا، 1 = خطا، 2 = دسترسی رد شد (Cloudflare)، 130 = متوقف شد.

هیچ چیز دستی لازم نیست و هیچ محدودیت امنیتی هم دور زده نمی‌شود.
"""

from __future__ import annotations

import argparse
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IS_WINDOWS = os.name == "nt"
BAR_WIDTH = 22
SPINNER = "|/-\\"

# مراحلی که در هر مسیر انجام می‌شوند و وزن‌شان (درصد نهایی نرمال می‌شود).
WEIGHTS = {
    "preflight": 4,
    "env": 4,
    "build": 47,
    "venv": 7,
    "deps": 25,
    "browser": 20,
    "db": 8,
    "migrate": 6,
    "scrape": 26,
}

PROBE_IMPORTS = (
    "import playwright, sqlalchemy, psycopg, pydantic_settings, fastapi, bs4, pytest"
)

# خط‌هایی از خروجی اسکرپر که ارزش دیدن دارند (بقیه در scraper.log می‌مانند).
KEEP_HINTS = (
    "run #",
    "===",
    "summary:",
    "ACCESS BLOCKED",
    "batch ",
    "blocked",
    "capped",
    "challenged",
    "database:",
    "discovering",
    "ERROR",
    "limit",
    "no pending",
    "queue empty",
    "queued",
    "resume:",
    "settings:",
    "sitemap",
    "Stopping",
    "throughput",
    "waiting",
    "WARNING",
)

EXIT_MEANING = {
    0: "بدون خطا",
    1: "خطا در پایگاه داده یا سایتمپ",
    2: "دسترسی رد شد (Cloudflare) — هیچ تلاشی برای دور زدن انجام نشد",
    130: "اجرا متوقف شد",
}


# --------------------------------------------------------------------------- #
# کنسول و نوار درصد
# --------------------------------------------------------------------------- #
def prepare_console() -> None:
    """خروجی UTF-8 تا متن فارسی روی کنسول ویندوز خطا ندهد."""
    if IS_WINDOWS:
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:  # noqa: BLE001 - بدون کنسول هم باید کار کند
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - جریان تغییرمسیر‌داده‌شده
            pass


class Console:
    """یک نوار درصد که در جای خودش به‌روز می‌شود."""

    def __init__(self) -> None:
        self._bar = ""

    @staticmethod
    def _write(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def progress(self, percent: float, label: str, note: str = "") -> None:
        percent = max(0.0, min(100.0, percent))
        filled = int(round(BAR_WIDTH * percent / 100.0))
        bar = "[" + "#" * filled + "-" * (BAR_WIDTH - filled) + "]"
        line = f"{bar} {percent:3.0f}%  {label}"
        if note:
            line += f"  |  {note}"
        pad = max(0, len(self._bar) - len(line))
        self._write("\r" + line + " " * pad)
        self._bar = line

    def line(self, text: str = "") -> None:
        if self._bar:
            self._write("\r" + " " * len(self._bar) + "\r")
            self._bar = ""
        self._write(text + "\n")


CONSOLE = Console()


def fatal(message: str, code: int = 1) -> None:
    """چاپ خطا و خروج؛ خروجی این تابع هرگز برنمی‌گردد."""
    CONSOLE.line()
    CONSOLE.line(f"  ✗ {message}")
    CONSOLE.line()
    raise SystemExit(code)


# --------------------------------------------------------------------------- #
# ابزارهای محیط
# --------------------------------------------------------------------------- #
def child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip().upper()] = value.strip().strip('"').strip("'")
    return values


def docker_compose() -> list[str] | None:
    """دستور compose، اگر Docker نصب باشد و daemon در حال اجرا باشد."""
    exe = shutil.which("docker")
    if not exe:
        return None
    try:
        info = subprocess.run(
            [exe, "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if info.returncode != 0:
        return None
    probe = subprocess.run(
        [exe, "compose", "version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    if probe.returncode == 0:
        return [exe, "compose"]
    legacy = shutil.which("docker-compose")
    return [legacy] if legacy else None


def venv_python() -> Path | None:
    parts = ("Scripts", "python.exe") if IS_WINDOWS else ("bin", "python")
    for folder in ("venv", ".venv"):
        candidate = ROOT.joinpath(folder, *parts)
        if candidate.exists():
            return candidate
    return None


def imports_available(python: Path) -> bool:
    result = subprocess.run(
        [str(python), "-c", PROBE_IMPORTS],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def chromium_present() -> bool:
    roots: list[Path] = []
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots.append(Path(local) / "ms-playwright")
    else:
        roots.append(Path.home() / ".cache" / "ms-playwright")
    for root in roots:
        if root.exists() and any(root.glob("chromium-*")):
            return True
    return False


def tidy_summary(line: str) -> str:
    """فقط بخش summary را از یک خط لاگ نگه می‌دارد (بدون تاریخ و سطح)."""
    index = line.find("summary:")
    return (line[index:] if index >= 0 else line).strip()


def stage_ranges(steps: list[str]) -> dict[str, tuple[float, float]]:
    total = sum(WEIGHTS[step] for step in steps)
    ranges: dict[str, tuple[float, float]] = {}
    acc = 0.0
    for step in steps:
        span = WEIGHTS[step] * 100.0 / total
        ranges[step] = (acc, acc + span)
        acc += span
    last = steps[-1]
    ranges[last] = (ranges[last][0], 100.0)
    return ranges


def run_stream(
    cmd: list[str],
    *,
    label: str,
    start: float,
    end: float,
    echo_filter=None,
    on_line=None,
    live_note=None,
) -> int:
    """دستور را اجرا می‌کند، خروجی را فیلتر می‌کند و درصد را زنده نگه می‌دارد."""
    CONSOLE.progress(start, label, "شروع")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=child_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        fatal(f"اجرای این دستور ممکن نشد: {' '.join(cmd)}\n     {exc}")

    lines: "queue.Queue[str | None]" = queue.Queue()

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()

    started = time.monotonic()
    fraction = 0.0
    note = ""
    spin = 0

    while True:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            spin += 1
            percent = start + (end - start) * fraction
            base = live_note() if live_note is not None else note
            spin_note = f"{base} {SPINNER[spin % 4]} {int(time.monotonic() - started)}s"
            CONSOLE.progress(percent, label, spin_note.strip())
            continue
        if line is None:
            break
        if on_line is not None:
            got = on_line(line)
            if got is not None:
                fraction = max(fraction, min(1.0, got))
        if echo_filter is not None and echo_filter(line):
            CONSOLE.line(line)
            note = ""
            continue
        if line.strip():
            note = line.strip()[:55]

    code = proc.wait()
    percent = start + (end - start) * fraction
    CONSOLE.progress(percent, label, f"کد خروج {code}" if code else "انجام شد")
    return code


# --------------------------------------------------------------------------- #
# مراحل
# --------------------------------------------------------------------------- #
def step_preflight(rng: tuple[float, float]) -> None:
    start, end = rng
    CONSOLE.progress(start, "بررسی پیش‌نیازها", f"پایتون {sys.version.split()[0]}")
    if sys.version_info < (3, 9):
        fatal("پایتون ۳.۹ یا بالاتر لازم است.")
    for name in ("requirements.txt", "app/scraper.py"):
        if not (ROOT / name).exists():
            fatal(f"فایل {name} پیدا نشد؛ start.py باید کنار پروژه اجرا شود.")
    CONSOLE.progress(end, "بررسی پیش‌نیازها", "انجام شد")


def step_env(rng: tuple[float, float]) -> None:
    start, end = rng
    CONSOLE.progress(start, "فایل تنظیمات .env")
    env_path = ROOT / ".env"
    if env_path.exists():
        CONSOLE.progress(end, "فایل تنظیمات .env", "از قبل موجود بود، دست نخورد")
        return
    example = ROOT / ".env.example"
    if not example.exists():
        fatal(".env نیست و .env.example هم پیدا نشد.")
    lines = [
        line
        for line in example.read_text(encoding="utf-8").splitlines()
        if line.strip() != "[TEMPLATE]"
    ]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    CONSOLE.line("  .env از روی .env.example ساخته شد.")
    CONSOLE.line("  اگر رمز پایگاه داده فرق دارد، فقط DATABASE_URL را در .env اصلاح کنید.")
    CONSOLE.progress(end, "فایل تنظیمات .env", "ساخته شد")


def step_venv(rng: tuple[float, float]) -> Path:
    start, end = rng
    python = venv_python()
    if python is not None:
        CONSOLE.progress(end, "محیط پایتون", "از قبل موجود بود")
        return python
    CONSOLE.progress(start, "ساخت محیط پایتون", "python -m venv venv")
    target = ROOT / "venv"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    result = subprocess.run(
        [sys.executable, "-m", "venv", str(target)],
        cwd=str(ROOT),
        env=child_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    python = venv_python()
    if result.returncode != 0 or python is None:
        detail = (result.stderr or result.stdout or "").strip()
        fatal(f"ساخت محیط پایتون ناموفق بود.\n     {detail}")
    CONSOLE.progress(end, "ساخت محیط پایتون", "انجام شد")
    return python


def step_deps(rng: tuple[float, float], python: Path) -> None:
    start, end = rng
    CONSOLE.progress(start, "نصب کتابخانه‌های پایتون")
    if imports_available(python):
        CONSOLE.progress(end, "کتابخانه‌های پایتون", "از قبل نصب بودند")
        return
    code = run_stream(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt"],
        label="نصب کتابخانه‌های پایتون",
        start=start,
        end=end,
    )
    if code != 0:
        fatal("نصب کتابخانه‌ها ناموفق بود. اتصال اینترنت و دسترسی pip را بررسی کنید.", code)


def step_browser(rng: tuple[float, float], python: Path) -> None:
    start, end = rng
    CONSOLE.progress(start, "مرورگر Chromium (Playwright)")
    if chromium_present():
        CONSOLE.progress(end, "مرورگر Chromium (Playwright)", "از قبل نصب بود")
        return
    CONSOLE.line("  Chromium نصب نیست؛ دانلود می‌شود (حدود ۱۵۰ مگابایت).")
    code = run_stream(
        [str(python), "-m", "playwright", "install", "chromium"],
        label="نصب مرورگر Chromium (Playwright)",
        start=start,
        end=end,
    )
    if code != 0:
        fatal("نصب Chromium ناموفق بود. دستور python -m playwright install chromium را دستی امتحان کنید.", code)


def step_database(rng: tuple[float, float], python: Path) -> None:
    start, end = rng
    check = "from app.database import check_database; check_database(); print('ok')"
    attempts = 10
    output = ""
    for attempt in range(1, attempts + 1):
        CONSOLE.progress(
            start + (end - start) * (attempt - 1) / attempts,
            "اتصال به PostgreSQL",
            f"تلاش {attempt}/{attempts}",
        )
        result = subprocess.run(
            [str(python), "-c", check],
            cwd=str(ROOT),
            env=child_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0:
            CONSOLE.progress(end, "اتصال به PostgreSQL", "برقرار شد")
            return
        output = (result.stdout + result.stderr).strip()
        time.sleep(1.5)
    fatal(
        "به PostgreSQL وصل نشد.\n"
        f"     {output.splitlines()[-1] if output else 'بدون جزئیات'}\n"
        "     راه‌حل‌ها: ۱) Docker را نصب کنید تا اسکریپت خودش پایگاه داده را بالا بیاورد،\n"
        "     ۲) یا PostgreSQL را نصب و DATABASE_URL را در .env درست کنید."
    )


def step_migrate(rng: tuple[float, float], python: Path) -> None:
    start, end = rng
    code = run_stream(
        [str(python), "-m", "app.migrations"],
        label="ساخت و به‌روزرسانی جدول‌ها",
        start=start,
        end=end,
        echo_filter=lambda line: True,
    )
    if code != 0:
        fatal("به‌روزرسانی جدول‌ها ناموفق بود.", code)


def step_scrape(rng: tuple[float, float], python: Path, args: argparse.Namespace) -> tuple[int, str]:
    """اجرای اسکرپر؛ درصد از تعداد آگهی پردازش‌شده نسبت به سهمیه همان اجرا می‌آید."""
    start, end = rng
    env_values = read_env_file(ROOT / ".env")
    try:
        budget = int(env_values.get("MAX_LISTINGS_PER_RUN", "1000"))
    except ValueError:
        budget = 1000
    budget = max(1, budget)

    cmd = [str(python), "-m", "app.scraper"]
    if not args.continuous:
        cmd.append("--once")
    if args.headed:
        cmd.append("--headed")
    if args.limit is not None:
        cmd += ["--limit", str(args.limit)]

    state = {"budget": budget, "processed": 0, "summary": ""}
    summary_re = re.compile(r"summary: discovered=\d+ processed=.*")
    limit_re = re.compile(r"max_listings_per_run=(\d+)")
    processed_re = re.compile(r"processed=(\d+)")

    def on_line(line: str):
        match = limit_re.search(line)
        if match:
            state["budget"] = max(1, int(match.group(1)))
        match = processed_re.search(line)
        if match:
            state["processed"] = int(match.group(1))
            return state["processed"] / state["budget"]
        return None

    def echo(line: str) -> bool:
        if summary_re.search(line):
            state["summary"] = tidy_summary(line)
            return True
        return any(hint in line for hint in KEEP_HINTS)

    code = run_stream(
        cmd,
        label="اجرای اسکرپر",
        start=start,
        end=end,
        echo_filter=echo,
        on_line=on_line,
        live_note=lambda: f"{state['processed']}/{state['budget']} آگهی",
    )
    return code, state["summary"]


# --------------------------------------------------------------------------- #
# مسیر Docker
# --------------------------------------------------------------------------- #
def docker_steps(compose: list[str], args: argparse.Namespace, ranges) -> int:
    env_values = read_env_file(ROOT / ".env")
    user = env_values.get("POSTGRES_USER") or "dubicars"
    database = env_values.get("POSTGRES_DB") or "dubicars"

    code = run_stream(
        compose + ["build"],
        label="ساخت ایمیج Docker",
        start=ranges["build"][0],
        end=ranges["build"][1],
    )
    if code != 0:
        fatal("ساخت ایمیج Docker ناموفق بود; متن خطای بالا را ببینید.", code)

    code = run_stream(
        compose + ["up", "-d", "db"],
        label="بالا آوردن PostgreSQL",
        start=ranges["db"][0],
        end=ranges["db"][0] + (ranges["db"][1] - ranges["db"][0]) * 0.4,
        echo_filter=lambda line: True,
    )
    if code != 0:
        fatal("بالا آوردن سرویس db ناموفق بود.", code)

    start, end = ranges["db"]
    ready = False
    for attempt in range(1, 41):
        CONSOLE.progress(
            start + (end - start) * 0.4 + (end - start) * 0.6 * attempt / 40,
            "انتظار برای آماده شدن PostgreSQL",
            f"تلاش {attempt}/40",
        )
        probe = subprocess.run(
            compose + ["exec", "-T", "db", "pg_isready", "-U", user, "-d", database],
            cwd=str(ROOT),
            env=child_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if probe.returncode == 0:
            ready = True
            break
        time.sleep(2)
    if not ready:
        fatal("PostgreSQL در کانتینر آماده نشد; خروجی docker compose logs db را ببینید.")
    CONSOLE.progress(end, "اتصال به PostgreSQL", "برقرار شد")

    code = run_stream(
        compose + ["run", "--rm", "-T", "--no-deps", "scraper", "python", "-m", "app.migrations"],
        label="ساخت و به‌روزرسانی جدول‌ها",
        start=ranges["migrate"][0],
        end=ranges["migrate"][1],
        echo_filter=lambda line: True,
    )
    if code != 0:
        fatal("به‌روزرسانی جدول‌ها در کانتینر ناموفق بود.", code)

    if args.no_scrape:
        return 0

    cmd = compose + ["--profile", "scrape", "run", "--rm", "-T", "scraper"]
    if not args.continuous:
        cmd.append("--once")
    if args.limit is not None:
        cmd += ["--limit", str(args.limit)]

    start, end = ranges["scrape"]
    budget = 1000
    try:
        budget = max(1, int(env_values.get("MAX_LISTINGS_PER_RUN", "1000")))
    except ValueError:
        pass
    state = {"budget": budget, "processed": 0, "summary": ""}
    summary_re = re.compile(r"summary: discovered=\d+ processed=.*")
    processed_re = re.compile(r"processed=(\d+)")

    def on_line(line: str):
        match = processed_re.search(line)
        if not match:
            return None
        state["processed"] = int(match.group(1))
        return state["processed"] / state["budget"]

    def echo(line: str) -> bool:
        if summary_re.search(line):
            state["summary"] = tidy_summary(line)
            return True
        return any(hint in line for hint in KEEP_HINTS)

    code = run_stream(
        cmd,
        label="اجرای اسکرپر (کانتینر)",
        start=start,
        end=end,
        echo_filter=echo,
        on_line=on_line,
        live_note=lambda: f"{state['processed']}/{state['budget']} آگهی",
    )
    args.docker_summary = state["summary"]
    return code


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="صفر تا صد: آماده‌سازی و اجرای اسکرپر دوبی‌کارز با یک دستور"
    )
    parser.add_argument("--continuous", action="store_true", help="اجراهای پشت سر هم تا وقتی متوقف شود")
    parser.add_argument("--no-scrape", action="store_true", help="فقط آماده‌سازی؛ اسکرپر اجرا نشود")
    parser.add_argument("--headed", action="store_true", help="پنجره Chromium دیده شود (مسیر محلی)")
    parser.add_argument("--limit", type=int, default=None, help="سقف آگهی این اجرا")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--docker", action="store_true", help="اجبار مسیر Docker")
    mode.add_argument("--local", action="store_true", help="اجبار مسیر پایتون محلی")
    return parser


def main(argv: list[str] | None = None) -> int:
    prepare_console()
    args = build_parser().parse_args(argv)
    args.docker_summary = ""

    CONSOLE.line("=" * 62)
    CONSOLE.line("  دوبی‌کارز — راه‌اندازی و اجرا، صفر تا صد")
    CONSOLE.line("=" * 62)

    compose = docker_compose()
    use_docker = bool(compose) and not args.local
    if args.docker and not compose:
        fatal(
            "Docker در دسترس نیست (نصب نیست یا daemon اجرا نشده).\n"
            "     Docker Desktop را نصب و اجرا کنید، یا --local بدهید."
        )

    mode_label = "Docker" if use_docker else "پایتون محلی"
    CONSOLE.line(f"  مسیر انتخاب‌شده: {mode_label}")
    CONSOLE.line("")

    steps = ["preflight", "env"]
    if use_docker:
        steps += ["build", "db", "migrate"]
    else:
        steps += ["venv", "deps", "browser", "db", "migrate"]
    if not args.no_scrape:
        steps.append("scrape")
    ranges = stage_ranges(steps)

    code = 0
    summary = ""

    try:
        step_preflight(ranges["preflight"])
        step_env(ranges["env"])

        if use_docker:
            code = docker_steps(compose or [], args, ranges)
            summary = args.docker_summary
        else:
            python = step_venv(ranges["venv"])
            step_deps(ranges["deps"], python)
            step_browser(ranges["browser"], python)
            step_database(ranges["db"], python)
            step_migrate(ranges["migrate"], python)
            if not args.no_scrape:
                code, summary = step_scrape(ranges["scrape"], python, args)
    except KeyboardInterrupt:
        CONSOLE.line("")
        CONSOLE.line("  اجرا با Ctrl+C متوقف شد؛ پیشرفت ذخیره شده و دفعه بعد ادامه می‌یابد.")
        return 130

    CONSOLE.progress(100, "پایان", "۱۰۰٪")
    CONSOLE.line("")
    CONSOLE.line("=" * 62)
    CONSOLE.line(f"  پایان: ۱۰۰٪   |   مسیر: {mode_label}")
    if args.no_scrape:
        CONSOLE.line("  فقط آماده‌سازی انجام شد؛ اسکرپر اجرا نشد (--no-scrape).")
    else:
        CONSOLE.line(f"  کد خروج: {code} — {EXIT_MEANING.get(code, 'خروج غیرمنتظره')}")
        if summary:
            CONSOLE.line(f"  {summary}")
        CONSOLE.line("  گزارش کامل: scraper.log")
    CONSOLE.line("=" * 62)

    return 0 if args.no_scrape else code


if __name__ == "__main__":
    sys.exit(main())
