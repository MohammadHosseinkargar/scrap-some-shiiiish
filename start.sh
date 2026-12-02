#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# صفر تا صد روی Ubuntu 22.04 (سرور یا دسکتاپ) — یک فایل، یک دستور:
#
#     sudo bash start.sh
#
# کارهایی که خودش انجام می‌دهد:
#   ۱. بررسی سیستم و فایل‌های پروژه
#   ۲. نصب Docker Engine و compose (اگر نصب نباشند)
#   ۳. ساخت .env از روی .env.example (اگر نباشد؛ فایل موجود دست نمی‌خورد)
#   ۴. ساخت ایمیج (پایتون + Chromium + همه کتابخانه‌های سیستمی داخلش)
#   ۵. بالا آوردن PostgreSQL و انتظار تا آماده شدنش
#   ۶. migration جدول‌ها
#   ۷. اجرای اسکرپر با نمایش درصد
#
# گزینه‌ها:
#   --continuous      اجراهای پشت سر هم تا توقف (پیش‌فرض: یک اجرا)
#   --no-scrape       فقط آماده‌سازی، بدون اجرای اسکرپر
#   --limit N         سقف آگهی همین اجرا (روی MAX_LISTINGS_PER_RUN اولویت دارد)
#   --help            همین راهنما
#
# کد خروج: 0 = بدون خطا، 1 = خطا، 2 = دسترسی رد شد (Cloudflare)، 130 = توقف.
# هیچ محدودیت امنیتی دور زده نمی‌شود و سقف ۵ اجرا در ساعت هم دست نمی‌خورد.
# ---------------------------------------------------------------------------
set -Eeuo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

BAR_WIDTH=22
LAST_LEN=0
LAST_PCT=-100
NO_SCRAPE=0
CONTINUOUS=0
LIMIT=""
declare -a COMPOSE=()
PG_USER="dubicars"
PG_DB="dubicars"

KEEP_HINTS=(
  "run #" "===" "summary:" "ACCESS BLOCKED" "batch " "blocked" "capped"
  "challenged" "database:" "discovering" "ERROR" "limit" "no pending"
  "queue empty" "queued" "resume:" "settings:" "sitemap" "Stopping"
  "throughput" "waiting" "WARNING"
)

# --------------------------------------------------------------------------- #
# نمایش درصد
# --------------------------------------------------------------------------- #
bar_enabled() { [[ -t 1 ]]; }

repeat_char() {
    local n=${2:-0}
    printf "%${n}s" '' | tr ' ' "${1:- }"
}

draw() {  # draw <percent> <label> [note]
    local pct=${1:-0} label=${2:-} note=${3:-}
    (( pct < 0 )) && pct=0
    (( pct > 100 )) && pct=100
    if bar_enabled; then
        local filled=$(( pct * BAR_WIDTH / 100 ))
        local line
        line="[$(repeat_char '#' "$filled")$(repeat_char '-' $(( BAR_WIDTH - filled )))] $(printf '%3d' "$pct")%  $label"
        [[ -n $note ]] && line+="  |  $note"
        local pad=0
        (( LAST_LEN > ${#line} )) && pad=$(( LAST_LEN - ${#line} ))
        printf '\r%s%*s' "$line" "$pad" ''
        LAST_LEN=${#line}
    else
        # بدون ترمینال (cron/systemd) فقط هر ۱۰ درصد یک خط ساده
        local bucket=$(( pct / 10 ))
        if (( bucket != LAST_PCT )); then
            LAST_PCT=$bucket
            printf '%3d%%  %s\n' "$pct" "$label"
        fi
    fi
}

finish() {  # finish <percent> <label> [note] — نوار را تمام می‌کند
    draw "${1:-100}" "${2:-}" "${3:-}"
    if bar_enabled; then printf '\n'; fi
    LAST_LEN=0
    LAST_PCT=-100
}

echo_line() {
    if bar_enabled && (( LAST_LEN > 0 )); then
        printf '\r%*s\r' "$LAST_LEN" ''
        LAST_LEN=0
    fi
    printf '%s\n' "$*"
}

fatal() {
    if bar_enabled && (( LAST_LEN > 0 )); then
        printf '\r%*s\r' "$LAST_LEN" ''
        LAST_LEN=0
    fi
    printf '\n  ✗ %s\n\n' "$*" >&2
    exit 1
}

# --------------------------------------------------------------------------- #
# ابزارها
# --------------------------------------------------------------------------- #
usage() {
    sed -n '2,30p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

parse_args() {
    while (( $# )); do
        case "$1" in
            --continuous|--loop) CONTINUOUS=1 ;;
            --no-scrape) NO_SCRAPE=1 ;;
            --limit) shift; LIMIT="${1:-}"; [[ -n $LIMIT ]] || fatal "--limit به یک عدد نیاز دارد." ;;
            --limit=*) LIMIT="${1#*=}" ;;
            --help|-h) usage; exit 0 ;;
            *) fatal "گزینه ناشناخته: $1 (برای راهنما: --help)" ;;
        esac
        shift
    done
}

ensure_root() {
    if [[ ${EUID:-$(id -u)} -eq 0 ]]; then
        return 0
    fi
    command -v sudo >/dev/null 2>&1 || fatal "برای نصب بسته‌ها root لازم است و sudo هم نصب نیست."
    echo_line "این اسکریپت برای نصب بسته‌ها به root نیاز دارد؛ با sudo دوباره اجرا می‌شود."
    exec sudo -E bash "${BASH_SOURCE[0]}" "$@"
}

docker_ready() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }

init_compose() {
    if docker compose version >/dev/null 2>&1; then
        COMPOSE=(docker compose)
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE=(docker-compose)
    else
        fatal "docker compose پیدا نشد. Docker را دوباره نصب کنید: curl -fsSL https://get.docker.com | sh"
    fi

    local raw major minor
    raw="$("${COMPOSE[@]}" version --short 2>/dev/null || "${COMPOSE[@]}" version 2>/dev/null || true)"
    raw="${raw#v}"
    raw="${raw%%-*}"
    major="${raw%%.*}"
    minor="${raw#*.}"
    minor="${minor%%.*}"
    if [[ $major =~ ^[0-9]+$ ]] && [[ $minor =~ ^[0-9]+$ ]]; then
        if (( major < 2 || (major == 2 && minor < 24) )); then
            fatal "Compose نسخه $major.$minor نصب است، اما docker-compose.yml به ۲.۲۴ یا بالاتر نیاز دارد.
     راه‌حل: Docker را به‌روزرسانی کنید: curl -fsSL https://get.docker.com | sh"
        fi
    fi
}

run_long() {  # run_long <start> <end> <label> <cmd...>
    local start=$1 end=$2 label=$3
    shift 3
    local log pid t0 code=0
    log="$(mktemp)"
    "$@" >"$log" 2>&1 &
    pid=$!
    t0=$SECONDS
    while kill -0 "$pid" 2>/dev/null; do
        draw "$start" "$label" "$(( SECONDS - t0 ))s"
        sleep 1
    done
    wait "$pid" || code=$?
    if (( code != 0 )); then
        echo_line ""
        echo_line "---- ۲۵ خط آخر خروجی ----"
        tail -n 25 "$log" || true
        rm -f "$log"
        fatal "«$label» با کد $code متوقف شد (خروجی بالا را ببینید)."
    fi
    rm -f "$log"
    finish "$end" "$label" "انجام شد ($(( SECONDS - t0 ))s)"
}

# --------------------------------------------------------------------------- #
# مراحل
# --------------------------------------------------------------------------- #
step_preflight() {
    draw 0 "بررسی پیش‌نیازها" "شروع"
    [[ -f requirements.txt ]] || fatal "requirements.txt پیدا نشد؛ start.sh باید داخل پوشه پروژه باشد."
    [[ -f docker-compose.yml ]] || fatal "docker-compose.yml پیدا نشد؛ start.sh باید داخل پوشه پروژه باشد."
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        if [[ ${ID:-} != "ubuntu" ]]; then
            echo_line "هشدار: این سیستم ${ID:-ناشناخته} است، نه Ubuntu (اسکریپت برای Ubuntu 22.04 نوشته شده)."
        elif [[ ${VERSION_ID:-} != "22.04" ]]; then
            echo_line "هشدار: نسخه Ubuntu برابر ${VERSION_ID} است، نه 22.04؛ معمولاً مشکلی پیش نمی‌آید."
        fi
    fi
    finish 3 "بررسی پیش‌نیازها" "فایل‌ها سر جایشان هستند"
}

step_install_docker() {  # step_install_docker <start> <end>
    local start=$1 end=$2
    export DEBIAN_FRONTEND=noninteractive

    # Docker نصب است ولی daemon خاموش است (مثلاً بعد از ری‌استارت سرور).
    if command -v docker >/dev/null 2>&1; then
        draw "$start" "راه‌اندازی daemon داکر" "docker نصب بود"
        systemctl enable --now docker >/dev/null 2>&1 || true
        if docker_ready; then
            finish "$end" "راه‌اندازی daemon داکر" "انجام شد"
            return 0
        fi
    fi

    draw "$start" "آماده‌سازی apt" "docker نصب نیست"
    apt-get update -qq || fatal "apt-get update ناموفق بود (اینترنت یا مخازن سرور را بررسی کنید)."
    apt-get install -y -qq ca-certificates curl gnupg >/dev/null || fatal "نصب پیش‌نیازهای apt ناموفق بود."

    draw $(( start + 4 )) "دریافت نصب‌کننده رسمی Docker"
    curl -fsSL https://get.docker.com -o /tmp/get-docker.sh \
        || fatal "دانلود https://get.docker.com ناموفق بود؛ اتصال اینترنت یا پروکسی سرور را بررسی کنید."

    run_long $(( start + 6 )) $(( end - 3 )) "نصب Docker Engine (چند دقیقه)" sh /tmp/get-docker.sh
    rm -f /tmp/get-docker.sh

    systemctl enable --now docker >/dev/null 2>&1 || true
    docker_ready || fatal "Docker نصب شد ولی daemon بالا نیامد: systemctl status docker را ببینید."
    finish "$end" "نصب Docker" "آماده است"
}

step_env() {  # step_env <start> <end>
    local start=$1 end=$2
    draw "$start" "فایل تنظیمات .env"
    if [[ -f .env ]]; then
        finish "$end" "فایل تنظیمات .env" "از قبل موجود بود، دست نخورد"
        return 0
    fi
    [[ -f .env.example ]] || fatal ".env نیست و .env.example هم پیدا نشد."
    sed '/^\[TEMPLATE\]$/d' .env.example > .env
    echo_line "  .env از روی .env.example ساخته شد."
    echo_line "  DATABASE_URL را برای داکر تغییر ندهید؛ compose خودش آن را به db:5432 تنظیم می‌کند."
    finish "$end" "فایل تنظیمات .env" "ساخته شد"
}

step_build() {  # step_build <start> <end>
    local start=$1 end=$2
    echo_line "  ساخت ایمیج: بار اول حدود ۱.۵ گیگابایت دانلود می‌شود (Chromium از پیش نصب است)."
    run_long "$start" "$end" "ساخت ایمیج Docker" "${COMPOSE[@]}" build
}

wait_for_db() {  # wait_for_db <start> <end>
    local start=$1 end=$2 i
    PG_USER="$(sed -n 's/^POSTGRES_USER=//p' .env 2>/dev/null | tail -n 1)"
    PG_DB="$(sed -n 's/^POSTGRES_DB=//p' .env 2>/dev/null | tail -n 1)"
    PG_USER="${PG_USER:-dubicars}"
    PG_DB="${PG_DB:-dubicars}"
    for i in $(seq 1 40); do
        draw $(( start + (end - start) * i / 40 )) "انتظار برای PostgreSQL" "تلاش $i/40"
        if "${COMPOSE[@]}" exec -T db pg_isready -U "$PG_USER" -d "$PG_DB" >/dev/null 2>&1; then
            finish "$end" "اتصال به PostgreSQL" "برقرار شد"
            return 0
        fi
        sleep 2
    done
    echo_line "---- لاگ سرویس db ----"
    "${COMPOSE[@]}" logs db 2>&1 | tail -n 30 || true
    fatal "PostgreSQL داخل کانتینر آماده نشد (لاگ بالا)."
}

step_db() {  # step_db <start> <end>
    local start=$1 end=$2
    mkdir -p logs blocked_pages
    run_long "$start" $(( start + (end - start) / 4 )) "بالا آوردن PostgreSQL" "${COMPOSE[@]}" up -d db
    wait_for_db $(( start + (end - start) / 4 )) "$end"
}

step_migrate() {  # step_migrate <start> <end>
    local start=$1 end=$2
    run_long "$start" "$end" "ساخت و به‌روزرسانی جدول‌ها" \
        "${COMPOSE[@]}" run --rm -T --no-deps scraper python -m app.migrations
}

should_keep() {
    local line=$1 hint
    for hint in "${KEEP_HINTS[@]}"; do
        [[ $line == *"$hint"* ]] && return 0
    done
    return 1
}

step_scrape() {  # step_scrape <start> <end>
    local start=$1 end=$2 budget=1000 line processed pct code=0
    local -a cmd=("${COMPOSE[@]}" --profile scrape run --rm -T scraper)
    (( CONTINUOUS )) || cmd+=(--once)
    [[ -n $LIMIT ]] && cmd+=(--limit "$LIMIT")

    budget="$(sed -n 's/^MAX_LISTINGS_PER_RUN=//p' .env 2>/dev/null | tail -n 1)"
    [[ $budget =~ ^[0-9]+$ ]] || budget=1000
    (( budget < 1 )) && budget=1

    draw "$start" "اجرای اسکرپر" "شروع (سقف $budget آگهی)"
    set +e
    "${cmd[@]}" 2>&1 | while IFS= read -r line; do
        if [[ $line =~ max_listings_per_run=([0-9]+) ]]; then
            budget=${BASH_REMATCH[1]}
            (( budget < 1 )) && budget=1
        fi
        if should_keep "$line"; then
            echo_line "$line"
        fi
        if [[ $line =~ processed=([0-9]+) ]]; then
            processed=${BASH_REMATCH[1]}
            pct=$(( start + (end - start) * processed / budget ))
            draw "$pct" "اجرای اسکرپر" "$processed/$budget آگهی"
        fi
    done
    code=${PIPESTATUS[0]}
    set -e
    finish "$end" "اجرای اسکرپر" "کد خروج $code"
    return "$code"
}

# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
main() {
    parse_args "$@"
    ensure_root "$@"

    echo_line "=============================================================="
    echo_line "  دوبی‌کارز — راه‌اندازی و اجرا روی Ubuntu، صفر تا صد"
    echo_line "=============================================================="

    step_preflight

    if docker_ready; then
        echo_line "  Docker از قبل نصب و در حال اجراست."
        init_compose
        # 3-6 -> 100
        R_ENV_START=3; R_ENV_END=6
        R_BUILD_START=6; R_BUILD_END=56
        R_DB_START=56; R_DB_END=66
        R_MIG_START=66; R_MIG_END=72
        R_SCRAPE_START=72; R_SCRAPE_END=100
    else
        echo_line "  Docker نصب نیست؛ خودش نصب می‌شود."
        step_install_docker 3 30
        init_compose
        docker_ready || fatal "Docker نصب شد ولی در دسترس نیست."
        R_ENV_START=30; R_ENV_END=33
        R_BUILD_START=33; R_BUILD_END=62
        R_DB_START=62; R_DB_END=70
        R_MIG_START=70; R_MIG_END=76
        R_SCRAPE_START=76; R_SCRAPE_END=100
    fi
    echo_line ""

    step_env "$R_ENV_START" "$R_ENV_END"
    step_build "$R_BUILD_START" "$R_BUILD_END"
    step_db "$R_DB_START" "$R_DB_END"
    step_migrate "$R_MIG_START" "$R_MIG_END"

    local code=0
    if (( NO_SCRAPE )); then
        finish 100 "پایان" "فقط آماده‌سازی"
    else
        step_scrape "$R_SCRAPE_START" "$R_SCRAPE_END" || code=$?
        finish 100 "پایان" "۱۰۰٪"
    fi

    echo_line ""
    echo_line "=============================================================="
    echo_line "  پایان: ۱۰۰٪   |   مسیر: Docker روی $(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-Ubuntu}" || echo Ubuntu)"
    if (( NO_SCRAPE )); then
        echo_line "  فقط آماده‌سازی انجام شد؛ اسکرپر اجرا نشد (--no-scrape)."
    else
        case $code in
            0) echo_line "  کد خروج: 0 — بدون خطا" ;;
            1) echo_line "  کد خروج: 1 — خطا در پایگاه داده یا سایتمپ" ;;
            2) echo_line "  کد خروج: 2 — دسترسی رد شد (Cloudflare)؛ هیچ تلاشی برای دور زدن انجام نشد" ;;
            130) echo_line "  کد خروج: 130 — اجرا متوقف شد؛ پیشرفت ذخیره شده است" ;;
            *) echo_line "  کد خروج: $code — خروج غیرمنتظره" ;;
        esac
        echo_line "  لاگ اسکرپر: ./logs/scraper.log"
        echo_line "  اجرای بعدی: sudo bash start.sh   (سقف ۵ اجرا در هر ۶۰ دقیقه)"
    fi
    echo_line "=============================================================="
    echo_line ""

    if (( NO_SCRAPE )); then
        exit 0
    fi
    exit "$code"
}

main "$@"
